"""Dev wallet, blacklist, volunteer bugs, leaderboard, emojis, UI panels, and the persistent scheduler."""

from __future__ import annotations

import logging
import os
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from rotest import features, notify, ops, tickets, ui
from rotest.bot import RoTestBot
from rotest.economy import LEADERBOARDS, EconomyError, can_give_blacklist, can_review_requests
from rotest.listings import log_action
from rotest.util import is_staff

log = logging.getLogger(__name__)
PANELS = {
    "request": (ui.request_panel_embed, ui.RequestPanelView),
    "services": (ui.services_embed, ui.PaidServicesView),
    "instant": (ui.instant_embed, ui.InstantTestView),
    "scheduled": (ui.scheduled_embed, ui.ScheduledTestView),
    "close": (ui.close_embed, ui.ScheduledCloseView),
}


class EconomyCog(commands.Cog):
    def __init__(self, bot: RoTestBot):
        self.bot = bot

    def _member(self, interaction: discord.Interaction) -> discord.Member | None:
        return interaction.user if isinstance(interaction.user, discord.Member) else None

    def _staff(self, interaction: discord.Interaction) -> bool:
        m = self._member(interaction)
        return is_staff(m, self.bot.cfg.staff_role_ids) or can_review_requests(m, self.bot.cfg.staff_role_ids)

    def _staff_position(self, guild: discord.Guild | None) -> int | None:
        role = guild.get_role(self.bot.cfg.staff_role_id) if guild else None
        return role.position if role else None

    async def cog_load(self) -> None:
        if self.bot.testing or os.environ.get("ROTEST_TESTING"):
            return
        for _, view_cls in PANELS.values():
            self.bot.add_view(view_cls(self.bot))
        self.tick.change_interval(seconds=max(15, int(self.bot.cfg.moderation_loop_seconds)))
        self.tick.start()

    async def cog_unload(self) -> None:
        if self.tick.is_running():
            self.tick.cancel()

    # ---------- wallet ----------

    @app_commands.command(name="balance", description="Show a dev's funding-wallet balance (reusable on future tests)")
    @app_commands.describe(user="Staff may check another dev")
    async def balance(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        target = user or interaction.user
        if target.id != interaction.user.id and not self._staff(interaction):
            await interaction.response.send_message("You can only view your own balance.", ephemeral=True)
            return
        bal = await ops.balance(self.bot.db, target.id)
        await interaction.response.send_message(
            f"{target.mention} balance: **{bal} Robux**. Usable on future tests only; withdrawals are not available.",
            ephemeral=True)

    @app_commands.command(name="deposit-confirm", description="Record a dev's confirmed group-fund deposit (staff)")
    @app_commands.describe(user="Dev who paid", amount="Robux received", note="Gamepass / receipt note")
    async def deposit_confirm(self, interaction: discord.Interaction, user: discord.User, amount: int, note: str | None = None) -> None:
        if not self._staff(interaction):
            await interaction.response.send_message("Only staff can confirm deposits.", ephemeral=True)
            return
        try:
            bal = await ops.confirm_deposit(self.bot.db, user.id, amount, interaction.user.id, note)
        except EconomyError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        text = f"Deposit of **{amount} Robux** confirmed for {user.mention} by {interaction.user.mention}. Balance: **{bal}**."
        await log_action(self.bot, content=text)
        if interaction.channel_id:
            tk = await self.bot.db.get_ticket_by_channel(interaction.channel_id)
            if tk:
                await tickets.log_ticket(self.bot, "deposit-confirmed", tk, interaction.user.id, text)
        await interaction.response.send_message(text, ephemeral=True)

    @app_commands.command(name="deposit-ticket", description="Open a private deposit ticket (staff send the gamepass link there)")
    async def deposit_ticket(self, interaction: discord.Interaction) -> None:
        try:
            msg = await tickets.open_deposit_ticket(self.bot, interaction)
            await interaction.response.send_message(msg, ephemeral=True)
        except tickets.TicketError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="checkout", description="Show the funding-wallet checkout for a test")
    async def checkout(self, interaction: discord.Interaction, test_id: str) -> None:
        test = await self.bot.db.get_test(test_id)
        if not test or (test["host_id"] != interaction.user.id and not self._staff(interaction)):
            await interaction.response.send_message("Unknown test, or not yours.", ephemeral=True)
            return
        co = ui.checkout_totals(test, await ops.balance(self.bot.db, int(test["host_id"])), self.bot.cfg.fees.dev_hosting_fee)
        await interaction.response.send_message(embed=ui.checkout_embed(self.bot, test, co), view=ui.CheckoutView(self.bot, test_id))

    @app_commands.command(name="mytests", description="Your hosted tests: balance, testers, bugs, spend")
    async def mytests(self, interaction: discord.Interaction) -> None:
        s = await features.dev_summary(self.bot.db, interaction.user.id)
        e = discord.Embed(title="My Tests", color=ui.PANEL_COLOR, description=(
            f"Balance **{s['balance']} Robux** · Tests {s['total_tests']} ({s['completed']} completed) · "
            f"Testers {s['total_testers']} · Bugs {s['total_bugs']} · Spend **{s['total_spend']} Robux**"))
        for t in s["tests"][:15]:
            e.add_field(name=f"{t['game_name']} · `{t['test_id']}`",
                        value=f"{t['test_type']} · {t['status']} · {t['testers']}/{t['tester_count'] or '∞'} testers · "
                              f"{t['bugs']} bugs · {t['spend']} Robux", inline=False)
        if not s["tests"]:
            e.add_field(name="No tests yet", value="Start one with `/test-request` or `/request-form`.")
        await interaction.response.send_message(embed=e, ephemeral=True)

    # ---------- panels ----------

    @app_commands.command(name="panel", description="Post a RoTest panel (staff)")
    @app_commands.choices(kind=[app_commands.Choice(name=n, value=n) for n in PANELS])
    async def panel(self, interaction: discord.Interaction, kind: app_commands.Choice[str]) -> None:
        if not self._staff(interaction):
            await interaction.response.send_message("Only staff can post panels.", ephemeral=True)
            return
        embed_fn, view_cls = PANELS[kind.value]
        embed = embed_fn(self.bot)
        if kind.value in {"instant", "scheduled"}:
            file, url = features.banner_file(kind.value)
            embed.set_image(url=url)
            await interaction.response.send_message(embed=embed, view=view_cls(self.bot), file=file)
            return
        await interaction.response.send_message(embed=embed, view=view_cls(self.bot))

    @app_commands.command(name="request-form", description="Open the test request form")
    async def request_form(self, interaction: discord.Interaction) -> None:
        await ui.start_form(interaction, self.bot, instant=True)

    # ---------- blacklist ----------

    blacklist = app_commands.Group(name="blacklist", description="30-day tester blacklist")

    @blacklist.command(name="add", description="Blacklist a member for 30 days (above-Staff roles only)")
    async def bl_add(self, interaction: discord.Interaction, user: discord.Member, reason: str | None = None) -> None:
        if not can_give_blacklist(self._member(interaction), self._staff_position(interaction.guild)):
            await interaction.response.send_message("Only roles above Staff can blacklist.", ephemeral=True)
            return
        expires = await ops.add_blacklist(self.bot.db, user.id, interaction.user.id, int(time.time()),
                                          self.bot.cfg.blacklist_days, reason)
        note = await self._set_role(interaction.guild, user.id, add=True)
        await notify.send_dm(self.bot, user.id, "blacklisted", reason=reason or "none given",
                             expires=notify.ts(expires))
        text = f"{user.mention} blacklisted until <t:{expires}:F> (<t:{expires}:R>). Role: {note}."
        await log_action(self.bot, content=text)
        file, url = features.banner_file("blacklist")
        embed = discord.Embed(title="Blacklisted", description=text, color=discord.Color.red()).set_image(url=url)
        await interaction.response.send_message(embed=embed, file=file, ephemeral=True)

    @blacklist.command(name="remove", description="Lift a blacklist early (above-Staff roles only)")
    async def bl_remove(self, interaction: discord.Interaction, user: discord.Member) -> None:
        if not can_give_blacklist(self._member(interaction), self._staff_position(interaction.guild)):
            await interaction.response.send_message("Only roles above Staff can lift a blacklist.", ephemeral=True)
            return
        await self.bot.db.remove_blacklist(user.id)
        note = await self._set_role(interaction.guild, user.id, add=False)
        await notify.send_dm(self.bot, user.id, "unblacklisted", how="been lifted by staff")
        await interaction.response.send_message(f"Blacklist lifted for {user.mention}. Role: {note}.", ephemeral=True)

    @blacklist.command(name="status", description="Show blacklist expiry")
    async def bl_status(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        row = await self.bot.db.get_blacklist((user or interaction.user).id)
        msg = "Not blacklisted." if not row else (
            f"Blacklisted until <t:{row['expires_unix']}:F> (<t:{row['expires_unix']}:R>). "
            "Each completed Volunteer Test removes 1 day.")
        await interaction.response.send_message(msg, ephemeral=True)

    async def _set_role(self, guild: discord.Guild | None, user_id: int, *, add: bool) -> str:
        role = guild.get_role(self.bot.cfg.blacklisted_role_id) if guild else None
        if role is None:
            return "role not found"
        member = guild.get_member(user_id) if guild else None
        if member is None:
            return "member not in server"
        try:
            await (member.add_roles if add else member.remove_roles)(role, reason="RoTest blacklist")
        except discord.HTTPException:
            return "missing permission"
        return "updated"

    # ---------- volunteer bugs ----------

    @app_commands.command(name="bug-add", description="Count bugs for a tester (volunteer tests cap at 3 per tester)")
    async def bug_add(self, interaction: discord.Interaction, test_id: str, user: discord.User, count: int = 1) -> None:
        test = await self.bot.db.get_test(test_id)
        if not test or (int(test["host_id"]) != interaction.user.id and not self._staff(interaction)):
            await interaction.response.send_message("Unknown test, or you are not its host/staff.", ephemeral=True)
            return
        try:
            total, accepted = await ops.record_bug(self.bot.db, test, user.id, count, int(time.time()),
                                                   self.bot.cfg.volunteer_max_bugs)
        except EconomyError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await features.award(self.bot, user.id)
        await interaction.response.send_message(
            f"Counted {accepted} bug(s) for {user.mention} on `{test_id}` (total {total}).", ephemeral=True)

    # ---------- leaderboard / emojis ----------

    @app_commands.command(name="leaderboard", description="Top testers and devs")
    @app_commands.choices(board=[app_commands.Choice(name=v, value=k) for k, v in LEADERBOARDS.items()])
    async def leaderboard(self, interaction: discord.Interaction, board: app_commands.Choice[str]) -> None:
        rows = await ops.leaderboard(self.bot.db, board.value, self.bot.cfg.default_timezone)
        body = "\n".join(f"**{i}.** <@{uid}> — {v}" for i, (uid, v) in enumerate(rows, 1)) or "No data yet."
        await interaction.response.send_message(
            embed=discord.Embed(title=f"{self.bot.cfg.emoji('leaderboard')} {LEADERBOARDS[board.value]}".strip(), description=body, color=ui.PANEL_COLOR))

    @app_commands.command(name="list-emojis", description="List this server's emojis with IDs (for config.yaml)")
    async def list_emojis(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this in a server.", ephemeral=True)
            return
        lines = [f"{e} `{e.name}` `{'<a' if e.animated else '<'}:{e.name}:{e.id}>`" for e in interaction.guild.emojis]
        text = "\n".join(lines) or "This server has no custom emojis."
        await interaction.response.send_message(text[:1990], ephemeral=True)

    # ---------- persistent scheduler ----------

    async def run_due(self, now: int | None = None) -> tuple[list[int], list[str]]:
        now = int(time.time()) if now is None else now
        expired = await ops.expire_blacklists(self.bot.db, now)
        guild = self.bot.get_guild(self.bot.cfg.guild_id) if self.bot.cfg.guild_id else None
        for uid in expired:
            await self._set_role(guild, uid, add=False)
            await notify.send_dm(self.bot, uid, "unblacklisted", how="expired")
        locked = await ops.lock_due(self.bot.db, now)
        await notify.queue_starting_soon(self.bot, now)
        await notify.flush_due(self.bot, now)
        await features.update_board(self.bot, now)
        await features.maybe_post_spotlight(self.bot, now)
        return expired, locked

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        await self.welcome(member.id)

    async def welcome(self, user_id: int) -> bool:
        """Stub: disabled unless notifications.welcome_enabled is true."""
        cfg = self.bot.cfg
        if not cfg.welcome_enabled:
            return False
        ch = {k: (f"<#{v}>" if str(v).isdigit() else v) for k, v in cfg.welcome_channels.items()}
        return await notify.send_dm(self.bot, user_id, "welcome", **ch, active_threshold=cfg.completions_for_active_tester,
                                    active_fee=cfg.fees.active_tester_pct, default_fee=cfg.fees.default_pct,
                                    verified=cfg.emoji("verified", "✅"))

    @tasks.loop(seconds=60)
    async def tick(self) -> None:
        try:
            await self.run_due()
        except Exception:
            log.exception("Moderation loop failed")

    @tick.before_loop
    async def before_tick(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: RoTestBot) -> None:
    await bot.add_cog(EconomyCog(bot))
