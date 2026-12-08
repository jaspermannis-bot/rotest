"""Template DMs. Every send fails silently (closed DMs are logged + audited, never raised)."""

from __future__ import annotations

import logging
import time
from typing import Any

import discord

log = logging.getLogger(__name__)

DEFAULT_TEMPLATES = {
    "active_tester": "🎉 You received the **Active Tester** role in RoTest! Your tester fee is now {fee_pct}%. "
                     "Keep doing Volunteer Tests to keep the role.",
    "active_reminder": "👋 Reminder: do a Volunteer Test in RoTest soon to keep your **Active Tester** role.",
    "paid": "💰 You were paid **{amount} Robux** for `{test_id}` ({game}). Fee: {fee} Robux.",
    "blacklisted": "⛔ You were blacklisted in RoTest until {expires}. Reason: {reason}. "
                   "You can still join Volunteer Tests; each one completed removes 1 day.",
    "unblacklisted": "✅ Your RoTest blacklist has {how}. You can join Paid Tests again.",
    "request_accepted": "✅ Your test request `{test_id}` ({game}) was accepted by staff.",
    "request_declined": "❌ Your test request `{test_id}` ({game}) was declined. Reason: {reason}",
    "achievement": "{medal} New RoTest achievement unlocked: **{badge}**!",
    "starting_soon": "⏰ `{test_id}` ({game}) starts {start}. Get ready!",
    "welcome": (
        "**Welcome to RoTest!**\n"
        "1. {verified} Verify your Roblox account with Bloxlink in {verify_channel}.\n"
        "2. **Devs:** request a test with `/test-request` or in {request_channel}; pay via the group-fund gamepass staff send in your ticket.\n"
        "3. **Testers:** join tests in {volunteer_channel} and {paid_channel}.\n"
        "4. **Active Tester:** complete {active_threshold} tests to get it (lower fee: {active_fee}% instead of {default_fee}%).\n"
        "Need help? Ask in {support_channel}."
    ),
}


class _Safe(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render(bot: Any, key: str, **values: Any) -> str:
    templates = getattr(bot.cfg, "dm_templates", None) or {}
    text = templates.get(key) or DEFAULT_TEMPLATES[key]
    return text.format_map(_Safe({k: ("—" if v is None or v == "" else v) for k, v in values.items()}))


async def send_dm(bot: Any, user_id: int, key: str, **values: Any) -> bool:
    if not getattr(bot.cfg, "dm_enabled", True):
        return False
    text = render(bot, key, **values)
    try:
        user = bot.get_user(int(user_id)) or await bot.fetch_user(int(user_id))
        await user.send(text)
        return True
    except (discord.Forbidden, discord.NotFound, discord.HTTPException, AttributeError) as exc:
        log.info("DM %s to %s failed silently: %s", key, user_id, exc)
        try:
            await bot.db.add_audit("dm_failed", 0, "user", str(user_id), {"template": key, "error": type(exc).__name__})
        except Exception:
            pass
        return False


def ts(unix: int, style: str = "F") -> str:
    return f"<t:{int(unix)}:{style}>"


async def active_tester_awarded(bot: Any, user_id: int, now: int | None = None) -> bool:
    now = int(time.time()) if now is None else now
    cfg = bot.cfg
    ok = await send_dm(bot, user_id, "active_tester", fee_pct=cfg.fees.active_tester_pct)
    for n in range(1, int(cfg.active_reminder_count) + 1):
        await bot.db.schedule_dm(f"remind:{user_id}:{n}", user_id, "active_reminder",
                                 now + n * int(cfg.active_reminder_interval_days) * 86400)
    return ok


async def queue_starting_soon(bot: Any, now: int) -> int:
    """Schedule one 'starting soon' DM per joined tester per test (dm_key makes it idempotent)."""
    lead = int(bot.cfg.starting_soon_minutes) * 60
    queued = 0
    for test in await bot.db.list_tests(statuses=["upcoming"]):
        start = int(test.get("start_unix") or 0)
        if not start or start <= now or start - lead > now:
            continue
        for p in await bot.db.list_participants(test["test_id"]):
            queued += await bot.db.schedule_dm(
                f"start:{test['test_id']}:{p['user_id']}", int(p["user_id"]), "starting_soon", now,
                {"test_id": test["test_id"], "game": test["game_name"], "start": ts(start, "R")})
    return queued


async def flush_due(bot: Any, now: int) -> int:
    sent = 0
    for row in await bot.db.due_dms(now):
        ok = await send_dm(bot, int(row["user_id"]), row["template"], **row["payload"])
        await bot.db.mark_dm_sent(row["dm_key"], 1 if ok else 2)  # 2 = failed (DMs closed); never retried
        sent += ok
    return sent
