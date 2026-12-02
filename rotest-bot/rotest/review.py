"""Approve / decline a pending test (shared by slash commands and ticket buttons)."""

from __future__ import annotations

import time
from typing import Any

import discord

from rotest import notify, ops
from rotest.economy import EconomyError, lock_time
from rotest.listings import log_action, refresh_test_messages
from rotest.util import UserFacingError


async def approve_pending_test(bot: Any, test_id: str, staff_id: int, now: int | None = None) -> dict[str, Any]:
    test = await bot.db.get_test(test_id)
    if not test:
        raise UserFacingError(f"Unknown test ID `{test_id}`.")
    if test["status"] != "pending":
        raise UserFacingError("Only pending tests can be approved.")
    now = int(time.time()) if now is None else now
    if test["test_type"] == "volunteer":
        base = int(test.get("start_unix") or 0) if not test.get("instant") else 0
        await bot.db.update_test(test_id, lock_unix=lock_time(max(base, now), bot.cfg.volunteer_lock_hours))
    else:
        try:
            charged = await ops.charge_for_test(bot.db, test, bot.cfg.fees.dev_hosting_fee)
        except EconomyError as exc:
            raise UserFacingError(
                f"Cannot accept `{test_id}`: {exc}. Send the dev the gamepass link in the ticket, "
                "then record it with `/deposit-confirm`."
            ) from exc
        await bot.db.add_audit("test_charged", staff_id, "test", test_id, {"amount": charged})
    status = "active" if test.get("instant") or (test.get("start_unix") and int(test["start_unix"]) <= now) else "upcoming"
    test = await bot.db.update_test(test_id, status=status) or test
    test = await refresh_test_messages(bot, test)
    await bot.db.add_audit("test_approved", staff_id, "test", test_id, {"status": status})
    await notify.send_dm(bot, int(test["host_id"]), "request_accepted", test_id=test_id, game=test["game_name"])
    await log_action(
        bot,
        embed=discord.Embed(
            title=f"Test approved · {test_id}",
            description=f"Approved by <@{staff_id}> as **{status}**.",
            color=discord.Color.green(),
        ),
    )
    return test


async def decline_pending_test(bot: Any, test_id: str, staff_id: int, reason: str | None = None) -> dict[str, Any]:
    test = await bot.db.get_test(test_id)
    if not test:
        raise UserFacingError(f"Unknown test ID `{test_id}`.")
    if test["status"] != "pending":
        raise UserFacingError("Only pending tests can be declined.")
    test = await bot.db.update_test(test_id, status="cancelled") or test
    await bot.db.add_audit("test_declined", staff_id, "test", test_id, {"reason": reason})
    await notify.send_dm(bot, int(test["host_id"]), "request_declined", test_id=test_id,
                         game=test["game_name"], reason=reason or "none given")
    text = f"Test request `{test_id}` was declined by staff." + (f" Reason: {reason}" if reason else "")
    if test.get("ticket_channel_id"):
        channel = bot.get_channel(int(test["ticket_channel_id"]))
        if channel is not None:
            try:
                await channel.send(text)
            except (discord.HTTPException, AttributeError):
                pass
    await log_action(bot, embed=discord.Embed(title=f"Test declined · {test_id}", description=text, color=discord.Color.red()))
    return test
