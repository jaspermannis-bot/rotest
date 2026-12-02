"""Bot factory and process entry helpers."""

from __future__ import annotations

import logging
from typing import Any

import discord
from discord.ext import commands

from rotest.config import BotConfig, config_warnings, load_config
from rotest.db import Database
from rotest.health import resolve_port, start_health_server
from rotest.participation import ParticipationView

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
        self._health = None

    async def setup_hook(self) -> None:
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
        for test in open_tests:
            self.add_view(ParticipationView(self, test["test_id"]))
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
