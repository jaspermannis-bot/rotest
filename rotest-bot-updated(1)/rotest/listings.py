"""Keep one editable listing message per test and post type-specific announcements."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

import discord

from rotest.discussion import AnnouncementView, ensure_discussion, update_discussion
from rotest.util import test_embed

if TYPE_CHECKING:
    from rotest.bot import RoTestBot

log = logging.getLogger(__name__)

LISTED_STATUSES = {"upcoming", "active", "ended"}


def announcement_channel_id(bot: RoTestBot, test: dict[str, Any]) -> int | None:
    ttype = test["test_type"]
    channels = bot.cfg.channels
    if ttype == "volunteer":
        return channels.volunteer or None
    if ttype == "paid":
        return channels.paid or None
    if ttype == "vip":
        if bot.cfg.vip_test.visibility == "announce_vip_channel":
            return channels.vip or None
        return None
    return None


def listing_channel_id(bot: RoTestBot, test: dict[str, Any]) -> int | None:
    """Scheduled tests (all types, including VIP) go to the upcoming channel.

    Active tests are listed on the live board (`channels.board`). A per-test
    message is only posted to `channels.active` when that channel is set and
    is not the same as the board (to avoid cluttering the board).
    """
    if test["status"] == "upcoming":
        return bot.cfg.channels.upcoming or None
    if test["status"] == "active" and test["test_type"] == "paid":
        active, board = bot.cfg.channels.active, bot.cfg.channels.board
        if active and active != board:
            return active
        return None
    return None


async def _get_channel(bot: RoTestBot, channel_id: int | None) -> discord.TextChannel | None:
    if not channel_id:
        return None
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None
    return channel if isinstance(channel, discord.abc.Messageable) else None  # type: ignore[return-value]


async def _delete_message(bot: RoTestBot, channel_id: int | None, message_id: int | None) -> None:
    if not channel_id or not message_id:
        return
    channel = await _get_channel(bot, channel_id)
    if channel is None:
        return
    try:
        msg = await channel.fetch_message(message_id)  # type: ignore[union-attr]
        await msg.delete()
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
        log.info("Could not delete message %s: %s", message_id, exc)


async def _upsert_message(
    bot: RoTestBot,
    *,
    channel_id: int,
    message_id: int | None,
    previous_channel_id: int | None,
    embed: discord.Embed,
    view: discord.ui.View | None,
) -> tuple[int, int] | None:
    """Edit the existing message if it is still in this channel; otherwise post a new one."""
    if message_id and previous_channel_id and previous_channel_id != channel_id:
        await _delete_message(bot, previous_channel_id, message_id)
        message_id = None
    channel = await _get_channel(bot, channel_id)
    if channel is None:
        return None
    if message_id:
        try:
            msg = await channel.fetch_message(message_id)  # type: ignore[union-attr]
            await msg.edit(embed=embed, view=view)
            return channel_id, msg.id
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            message_id = None
    try:
        msg = await channel.send(embed=embed, view=view)  # type: ignore[union-attr]
        return channel_id, msg.id
    except (discord.Forbidden, discord.HTTPException) as exc:
        log.warning("Could not send listing/announcement to %s: %s", channel_id, exc)
        return None


async def ensure_vip_channel(bot: RoTestBot, guild: discord.Guild | None) -> int | None:
    """Return the VIP Test announcement channel, auto-creating a role-locked one if configured."""
    if bot.cfg.channels.vip:
        return bot.cfg.channels.vip
    stored = await bot.db.get_kv("private_channel_id")
    if stored and stored.isdigit():
        channel_id = int(stored)
        if guild is None or guild.get_channel(channel_id) or bot.get_channel(channel_id):
            bot.cfg.channels.vip = channel_id
            return channel_id
    if not bot.cfg.vip_test.auto_create_channel or guild is None:
        return None
    name = bot.cfg.vip_test.channel_name or "vip-tests"
    existing = discord.utils.get(guild.text_channels, name=name)
    if existing:
        await bot.db.set_kv("private_channel_id", str(existing.id))
        bot.cfg.channels.vip = existing.id
        return existing.id
    role = discord.utils.get(guild.roles, name=bot.cfg.experienced_tester_role_name)
    overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            manage_channels=True,
            manage_messages=True,
            embed_links=True,
            read_message_history=True,
        ),
    }
    if role:
        overwrites[role] = discord.PermissionOverwrite(
            view_channel=True, read_message_history=True, send_messages=False
        )
    else:
        log.warning(
            "Role %s not found; %s will be staff-only until the role exists",
            bot.cfg.experienced_tester_role_name,
            name,
        )
    for role_id in bot.cfg.staff_role_ids:
        staff_role = guild.get_role(role_id)
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, embed_links=True
            )
    try:
        channel = await guild.create_text_channel(
            name=name,
            overwrites=overwrites,
            reason="RoTest VIP Test announcements (Experienced Testers only)",
        )
    except (discord.Forbidden, discord.HTTPException) as exc:
        log.warning("Could not auto-create #%s: %s", name, exc)
        return None
    await bot.db.set_kv("private_channel_id", str(channel.id))
    bot.cfg.channels.vip = channel.id
    log.info("Auto-created VIP test channel %s (%s)", channel.name, channel.id)
    return channel.id


async def refresh_test_messages(bot: RoTestBot, test: dict[str, Any]) -> dict[str, Any]:
    """Create or edit the single listing and announcement messages for a test."""
    lock = getattr(bot, "test_lock", None)
    if lock is None:
        return await _refresh_test_messages(bot, test)
    async with lock(f"messages:{test['test_id']}"):
        current = await bot.db.get_test(test["test_id"])
        return await _refresh_test_messages(bot, current or test)


async def _refresh_test_messages(bot: RoTestBot, test: dict[str, Any]) -> dict[str, Any]:
    participants = await bot.db.list_participants(test["test_id"])
    status = test["status"]
    target_listing = listing_channel_id(bot, test) if status in LISTED_STATUSES else None
    fields: dict[str, Any] = {}
    if not target_listing:
        await _delete_message(bot, test.get("listing_channel_id"), test.get("listing_message_id"))
        fields["listing_channel_id"] = None
        fields["listing_message_id"] = None
    else:
        kind = "listing"
        result = await _upsert_message(
            bot,
            channel_id=target_listing,
            message_id=test.get("listing_message_id"),
            previous_channel_id=test.get("listing_channel_id"),
            embed=test_embed(test, participants, kind=kind),
            view=None,
        )
        if result:
            fields["listing_channel_id"], fields["listing_message_id"] = result

    if (
        test["test_type"] == "vip"
        and bot.cfg.vip_test.visibility == "announce_vip_channel"
        and not bot.cfg.channels.vip
        and status in LISTED_STATUSES
    ):
        guild = None
        if bot.cfg.guild_id:
            guild = bot.get_guild(bot.cfg.guild_id)
        if guild is None and bot.guilds:
            guild = bot.guilds[0]
        await ensure_vip_channel(bot, guild)
    target_announce = announcement_channel_id(bot, test) if status in LISTED_STATUSES | {"completed"} else None
    if status == "cancelled" or not target_announce:
        if status == "cancelled":
            thread_id = await bot.db.get_kv(f"discussion:{test['test_id']}")
            thread = await _get_channel(bot, int(thread_id)) if thread_id else None
            if isinstance(thread, discord.Thread):
                await update_discussion(bot, test, thread, int(time.time()))
            await _delete_message(
                bot, test.get("announcement_channel_id"), test.get("announcement_message_id")
            )
            fields["announcement_channel_id"] = None
            fields["announcement_message_id"] = None
        elif not target_announce and status not in LISTED_STATUSES:
            await _delete_message(
                bot, test.get("announcement_channel_id"), test.get("announcement_message_id")
            )
            fields["announcement_channel_id"] = None
            fields["announcement_message_id"] = None
    else:
        thread = None
        source = await _get_channel(bot, target_announce)
        if isinstance(source, discord.TextChannel):
            try:
                thread = await ensure_discussion(bot, test, source)
                await update_discussion(bot, test, thread, int(time.time()))
            except discord.HTTPException:
                log.exception("Could not update discussion for %s", test["test_id"])
        view = AnnouncementView(bot, test, thread)
        result = await _upsert_message(
            bot,
            channel_id=target_announce,
            message_id=test.get("announcement_message_id"),
            previous_channel_id=test.get("announcement_channel_id"),
            embed=test_embed(test, participants, kind="announce"),
            view=view,
        )
        if result:
            fields["announcement_channel_id"], fields["announcement_message_id"] = result

    if fields:
        test = await bot.db.update_test(test["test_id"], **fields) or test
    try:
        from rotest.features import update_board

        await update_board(bot)
    except Exception:
        log.exception("Live board update failed")
    return test


async def notify_participants(
    bot: RoTestBot,
    test: dict[str, Any],
    message: str,
) -> None:
    participants = await bot.db.list_participants(test["test_id"])
    failed = 0
    for row in participants:
        try:
            user = await bot.fetch_user(int(row["user_id"]))
            await user.send(message)
        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
            failed += 1
    if failed and test.get("ticket_channel_id"):
        channel = await _get_channel(bot, test["ticket_channel_id"])
        if channel is not None:
            try:
                await channel.send(message)  # type: ignore[union-attr]
            except (discord.Forbidden, discord.HTTPException):
                pass


async def log_action(bot: RoTestBot, content: str | None = None, embed: discord.Embed | None = None) -> None:
    channel = await _get_channel(bot, bot.cfg.channels.logs or None)
    if channel is None:
        return
    try:
        await channel.send(content=content, embed=embed)  # type: ignore[union-attr]
    except (discord.Forbidden, discord.HTTPException) as exc:
        log.info("Could not write admin log: %s", exc)
