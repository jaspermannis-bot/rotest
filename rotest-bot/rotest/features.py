"""Achievements, live test board, monthly spotlight, dev /mytests stats."""

from __future__ import annotations

import calendar
import io
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import discord

from rotest import images, notify, ops
from rotest.economy import longest_streak

log = logging.getLogger(__name__)

# key: (label, metric, threshold). Overridable via config `achievements:`.
DEFAULT_ACHIEVEMENTS: dict[str, tuple[str, str, int]] = {
    "first_test": ("First test", "tests", 1),
    "first_bug": ("First bug", "bugs", 1),
    "bugs_10": ("10 bugs", "bugs", 10),
    "tests_5": ("5 tests", "tests", 5),
    "tests_10": ("10 tests", "tests", 10),
    "tests_25": ("25 tests", "tests", 25),
    "streak_3": ("3-day streak", "streak", 3),
    "streak_7": ("7-day streak", "streak", 7),
    "first_vip": ("First VIP test", "vip", 1),
    "robux_1000": ("1000 Robux earned", "earned", 1000),
    "robux_10000": ("10000 Robux earned", "earned", 10000),
}


def achievement_defs(cfg: Any) -> dict[str, tuple[str, str, int]]:
    return getattr(cfg, "achievements", None) or DEFAULT_ACHIEVEMENTS


async def metrics(db: Any, user_id: int, tz_name: str = "Asia/Kolkata") -> dict[str, int]:
    times = (await db.completion_times()).get(user_id, [])
    return {
        "tests": await db.scalar("SELECT COUNT(*) FROM completions WHERE user_id = ?", (user_id,)),
        "bugs": await db.scalar("SELECT COALESCE(SUM(counted), 0) FROM bugs WHERE user_id = ?", (user_id,)),
        "streak": longest_streak(times, tz_name),
        "vip": await db.scalar(
            "SELECT COUNT(*) FROM completions c JOIN tests t ON t.test_id = c.test_id "
            "WHERE c.user_id = ? AND t.test_type IN ('vip', 'private')", (user_id,)),
        "earned": await db.scalar("SELECT COALESCE(SUM(amount), 0) FROM rewards WHERE user_id = ?", (user_id,)),
    }


async def award(bot: Any, user_id: int) -> list[str]:
    """Award every earned, not-yet-stored achievement once (DB primary key dedups). DM optional."""
    m = await metrics(bot.db, user_id, bot.cfg.default_timezone)
    new = []
    for key, (label, metric, threshold) in achievement_defs(bot.cfg).items():
        if m.get(metric, 0) >= threshold and await bot.db.add_achievement(user_id, key):
            new.append(key)
            if getattr(bot.cfg, "achievement_dm", True):
                await notify.send_dm(bot, user_id, "achievement", badge=label, medal=bot.cfg.emoji("achievements", "🏅"))
    return new


def labels(cfg: Any, keys: list[str]) -> list[str]:
    defs = achievement_defs(cfg)
    return [defs[k][0] for k in keys if k in defs]


# ---------- live test board ----------

BOARD_KEY = "board_message_id"


async def board_embed(bot: Any, now: int) -> discord.Embed:
    e = discord.Embed(title="Live Test Board", color=discord.Color.from_rgb(245, 166, 35))
    lines = []
    for t in await bot.db.list_tests(statuses=["upcoming", "active"]):
        if t["test_type"] == "volunteer" and int(t.get("locked") or 0):
            continue
        joined = await bot.db.participant_count(t["test_id"])
        cap = t.get("tester_count")
        slots = f"{max(0, int(cap) - joined)}/{cap} open" if cap else f"{joined} joined · unlimited"
        if cap and joined >= int(cap):
            continue
        reward = int(t.get("per_tester_payment") or 0)
        start, end = int(t.get("start_unix") or 0), int(t.get("end_unix") or 0)
        when = f"starts <t:{start}:R>" if start > now else (f"ends <t:{end}:R>" if end else "live")
        kind = {"vip": f"{bot.cfg.emoji('vip')} VIP".strip(), "paid": "Paid", "volunteer": "Volunteer"}.get(t["test_type"], t["test_type"])
        lines.append(f"**{t['game_name']}** · {kind} · `{t['test_id']}`\n"
                     f"{slots} · {f'{reward} Robux/tester' if reward else 'volunteer'} · {when}")
    e.description = "\n\n".join(lines[:20]) or "No open tests right now."
    e.set_footer(text="Updates automatically · countdowns tick on their own")
    return e


async def update_board(bot: Any, now: int | None = None) -> int | None:
    """Edit the single stored board message; recreate it if missing. Returns the message id."""
    channel_id = getattr(bot.cfg.channels, "board", 0)
    if not channel_id:
        return None
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except discord.HTTPException:
            return None
    now = int(datetime.now(timezone.utc).timestamp()) if now is None else now
    embed = await board_embed(bot, now)
    stored = await bot.db.get_kv(BOARD_KEY)
    if stored:
        try:
            msg = await channel.fetch_message(int(stored))
            await msg.edit(embed=embed)
            return int(stored)
        except discord.NotFound:
            log.info("Board message %s was deleted; recreating", stored)
        except discord.HTTPException as exc:
            log.warning("Board edit failed: %s", exc)
            return int(stored)
    msg = await channel.send(embed=embed)
    await bot.db.set_kv(BOARD_KEY, str(msg.id))
    return int(msg.id)


# ---------- monthly spotlight (previous calendar month, IST) ----------

def spotlight_due(now: int, tz_name: str, day: int, hhmm: str) -> tuple[bool, str, datetime, datetime]:
    """True once the configured local day/time of this month has passed. Window is the previous calendar month."""
    local = datetime.fromtimestamp(now, ZoneInfo(tz_name))
    h, m = (int(x) for x in hhmm.split(":"))
    last = calendar.monthrange(local.year, local.month)[1]
    post_at = local.replace(day=min(max(int(day), 1), last), hour=h, minute=m, second=0, microsecond=0)
    month_start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev_start = (month_start - timedelta(days=1)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    label = f"{prev_start.year}-{prev_start.month:02d}"
    return local >= post_at, label, prev_start, month_start


def month_title(label: str) -> str:
    try:
        y, m = label.split("-")
        return datetime(int(y), int(m), 1).strftime("%B %Y")
    except (ValueError, TypeError):
        return label


async def maybe_post_spotlight(bot: Any, now: int) -> bool:
    cfg = bot.cfg
    channel_id = getattr(cfg.channels, "spotlight", 0)
    if not channel_id:
        return False
    due, label, start, end = spotlight_due(now, cfg.default_timezone, cfg.spotlight_day, cfg.spotlight_time)
    key = f"spotlight:{label}"
    if not due or await bot.db.get_kv(key):
        return False
    rows = (await bot.db.week_stats(start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()))[:5]
    names = []
    for uid, tests, robux in rows:
        rec = await bot.db.get_user(uid) or {}
        names.append((str(rec.get("username") or uid), tests, robux))
    channel = bot.get_channel(channel_id)
    if channel is None:
        return False
    await bot.db.set_kv(key, str(now))  # mark first: a crash after this never double-posts
    title = month_title(label)
    file = discord.File(io.BytesIO(images.spotlight_card(title, names)), filename="spotlight.png")
    embed = discord.Embed(
        title=f"{bot.cfg.emoji('spotlight')} Top 5 Testers of the Month · {title}".strip(),
        color=discord.Color.from_rgb(255, 214, 64),
        description="\n".join(f"**{i}.** <@{uid}> — {t} tests · {r} Robux"
                              for i, (uid, t, r) in enumerate(rows, 1)) or "No completed tests last month.")
    embed.set_image(url="attachment://spotlight.png")
    await channel.send(embed=embed, file=file)
    return True


# ---------- dev stats ----------

async def dev_summary(db: Any, host_id: int) -> dict[str, Any]:
    tests = await db.dev_tests(host_id)
    return {
        "balance": await ops.balance(db, host_id),
        "tests": tests,
        "total_tests": len(tests),
        "total_spend": sum(int(t["spend"]) for t in tests),
        "total_testers": sum(int(t["testers"]) for t in tests),
        "total_bugs": sum(int(t["bugs"]) for t in tests),
        "completed": sum(1 for t in tests if t["status"] == "completed"),
    }


def banner_file(kind: str) -> tuple[discord.File, str]:
    path = images.ensure_banner(kind)
    return discord.File(str(path), filename=f"banner_{kind}.png"), f"attachment://banner_{kind}.png"
