"""Bot factory and process entry helpers."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import discord
from discord.ext import commands

from rotest.config import BotConfig, config_warnings, load_config
from rotest.db import Database
from rotest.health import resolve_port, start_health_server

log = logging.getLogger(__name__)

COGS = (
    "rotest.cogs.requests",
    "rotest.cogs.manage",
    "rotest.cogs.listings",
    "rotest.cogs.profile",
    "rotest.cogs.payments",
    "rotest.cogs.economy",
)


class RoTestBot(commands.Bot):
    def __init__(self, cfg: BotConfig, db: Database, *, testing: bool = False):
        intents = discord.Intents.default()
        intents.members = True
        intents.guilds = True
        super().__init__(command_prefix="!", intents=intents, help_command=None)
        self.cfg = cfg
        self.db = db
        self.testing = testing
        self.drafts: dict[int, Any] = {}
        self._test_locks: dict[str, asyncio.Lock] = {}
        self._health = None

    def test_lock(self, test_id: str) -> asyncio.Lock:
        return self._test_locks.setdefault(test_id, asyncio.Lock())

    async def setup_hook(self) -> None:
        self.tree.interaction_check = self.check_command_access
        await self.db.connect()
        for extension in COGS:
            await self.load_extension(extension)
        if self.testing:
            return
        for warning in config_warnings(self.cfg):
            log.warning("Config: %s", warning)
        self._health = await start_health_server(resolve_port(self.cfg.health_port))
        # Re-register persistent views only. Do not refresh/post listings on startup.
        open_tests = await self.db.list_tests(statuses=["pending", "upcoming", "active", "ended"])
        from rotest.discussion import ReportButton, RewardListView

        for test in open_tests:
            test_id = test["test_id"]
            view = discord.ui.View(timeout=None)
            view.add_item(ReportButton(test_id))
            self.add_view(view)
            self.add_view(RewardListView(test_id))
        from rotest.tickets import register_ticket_views

        register_ticket_views(self, await self.db.list_open_tickets())
        try:
            if self.cfg.guild_id:
                guild = discord.Object(id=self.cfg.guild_id)
                self.tree.copy_global_to(guild=guild)
                await self.tree.sync(guild=guild)
                log.info("Command tree synced to guild %s", self.cfg.guild_id)
            else:
                await self.tree.sync()
                log.info("Command tree synced globally")
        except discord.HTTPException as exc:
            log.error("Command tree sync failed (bot still running): %s", exc)

    async def check_command_access(self, interaction: discord.Interaction) -> bool:
        if (interaction.data or {}).get("name") in {"profile", "balance", "leaderboard"}:
            return True
        member = interaction.user
        if isinstance(member, discord.Member):
            staff = member.guild.get_role(self.cfg.staff_role_id)
            if staff and member.top_role > staff:
                return True
        await interaction.response.send_message("This command is for roles above Staff.", ephemeral=True)
        return False

    async def close(self) -> None:
        if self._health is not None:
            self._health.close()
            await self._health.wait_closed()
            self._health = None
        await super().close()
        await self.db.close()

    async def on_ready(self) -> None:
        log.info("Logged in as %s (%s)", self.user, self.user.id if self.user else "?")
        if self.cfg.guild_id:
            guild = self.get_guild(self.cfg.guild_id)
            if guild is None:
                log.warning(
                    "Bot is not a member of guild %s. Invite it with scopes "
                    "bot + applications.commands and permissions 268561488.",
                    self.cfg.guild_id,
                )
            else:
                log.info("Present in guild %s (%s)", guild.name, guild.id)


def create_bot(
    cfg: BotConfig | None = None,
    db: Database | None = None,
    *,
    testing: bool = False,
) -> RoTestBot:
    cfg = cfg or load_config()
    db = db or Database(cfg.database_path)
    return RoTestBot(cfg, db, testing=testing)
