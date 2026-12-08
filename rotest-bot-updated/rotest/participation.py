"""Join / leave a test, shared by buttons and slash commands."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import aiosqlite
import discord

import time

from rotest import ops
from rotest.economy import can_join, has_role_id, is_locked
from rotest.util import UserFacingError, has_experienced_tester, is_staff

if TYPE_CHECKING:
    from rotest.bot import RoTestBot

JOINABLE = {"upcoming", "active"}


async def _load(bot: RoTestBot, test_id: str) -> dict[str, Any]:
    test = await bot.db.get_test(test_id)
    if not test:
        raise UserFacingError("Unknown test ID.")
    return test


async def join_test(
    bot: RoTestBot,
    member: discord.Member | discord.User,
    test_id: str,
    *,
    channel_id: int | None = None,
    guild_member: discord.Member | None = None,
) -> str:
    test = await _load(bot, test_id)
    if test["status"] not in JOINABLE:
        raise UserFacingError("This test is not open for new participants.")
    if member.id == int(test["host_id"]):
        raise UserFacingError("The host cannot join their own test as a tester.")
    now = int(time.time())
    if test["test_type"] == "volunteer" and (int(test.get("locked") or 0) or is_locked(test.get("lock_unix"), now)):
        raise UserFacingError("This volunteer test is locked (24h after start).")
    blacklisted = await ops.is_blacklisted(bot.db, member.id, now) or has_role_id(guild_member, bot.cfg.blacklisted_role_id)
    if not can_join(test["test_type"], blacklisted):
        raise UserFacingError("Blacklisted members can only join Volunteer Tests until the blacklist expires.")
    if test["test_type"] == "vip":
        if not (
            has_experienced_tester(guild_member, bot.cfg.experienced_tester_role_name)
            or has_role_id(guild_member, bot.cfg.experienced_tester_role_id)
        ):
            raise UserFacingError(
                f"Only members with the **{bot.cfg.experienced_tester_role_name}** role can join VIP Tests."
            )
    if await bot.db.is_participant(test_id, member.id):
        raise UserFacingError("You have already joined this test.")
    cap = test.get("tester_count")
    if cap:
        current = await bot.db.participant_count(test_id)
        if current >= int(cap):
            raise UserFacingError("This test is full.")
    try:
        await bot.db.add_participant(test_id, member.id)
        await bot.db.upsert_user(member.id, getattr(member, "display_name", None) or str(member))
    except aiosqlite.IntegrityError as exc:
        raise UserFacingError("You have already joined this test.") from exc
    return f"You joined **{test['game_name']}** (`{test_id}`)."


async def leave_test(
    bot: RoTestBot,
    member: discord.Member | discord.User,
    test_id: str,
) -> str:
    test = await _load(bot, test_id)
    if test["status"] not in JOINABLE:
        raise UserFacingError("You can only leave a test while it is upcoming or active.")
    removed = await bot.db.remove_participant(test_id, member.id)
    if not removed:
        raise UserFacingError("You are not a participant of this test.")
    return f"You left **{test['game_name']}** (`{test_id}`)."


class ParticipationView(discord.ui.View):
    """Persistent join/leave buttons. Re-registered for each open test on startup."""

    def __init__(self, bot: RoTestBot, test_id: str):
        super().__init__(timeout=None)
        self.bot = bot
        self.test_id = test_id
        self.add_item(_JoinButton(test_id))
        self.add_item(_LeaveButton(test_id))


class _JoinButton(discord.ui.Button):
    def __init__(self, test_id: str):
        super().__init__(
            style=discord.ButtonStyle.success,
            label="Join Test",
            custom_id=f"rotest:join:{test_id}",
        )

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        from rotest.listings import refresh_test_messages

        view: ParticipationView = self.view  # type: ignore[assignment]
        try:
            member = interaction.user
            msg = await join_test(
                view.bot,
                member,
                view.test_id,
                channel_id=interaction.channel_id,
                guild_member=member if isinstance(member, discord.Member) else None,
            )
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(msg, ephemeral=True)
        test = await view.bot.db.get_test(view.test_id)
        if test:
            await refresh_test_messages(view.bot, test)


class _LeaveButton(discord.ui.Button):
    def __init__(self, test_id: str):
        super().__init__(
            style=discord.ButtonStyle.secondary,
            label="Leave Test",
            custom_id=f"rotest:leave:{test_id}",
        )

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        from rotest.listings import refresh_test_messages

        view: ParticipationView = self.view  # type: ignore[assignment]
        try:
            msg = await leave_test(view.bot, interaction.user, view.test_id)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(msg, ephemeral=True)
        test = await view.bot.db.get_test(view.test_id)
        if test:
            await refresh_test_messages(view.bot, test)
