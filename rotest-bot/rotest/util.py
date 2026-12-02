"""Shared helpers: permissions, URLs, embeds, staff checks."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import discord

from rotest.scheduling import discord_timestamp

TYPE_LABELS = {
    "volunteer": "Volunteer Test",
    "paid": "Paid Test",
    "vip": "VIP Test",
}
TYPE_COLORS = {
    "volunteer": discord.Color.green(),
    "paid": discord.Color.gold(),
    "vip": discord.Color.purple(),
}
STATUS_LABELS = {
    "pending": "Pending approval",
    "upcoming": "Upcoming",
    "active": "Active",
    "ended": "Ended — awaiting completion",
    "completed": "Completed",
    "cancelled": "Cancelled",
}


class UserFacingError(Exception):
    """An error message that can be shown to the Discord user."""


def is_valid_url(value: str) -> bool:
    try:
        parsed = urlparse((value or "").strip())
    except Exception:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def has_experienced_tester(member: discord.Member | None, role_name: str) -> bool:
    if member is None or not isinstance(member, discord.Member) or not role_name:
        return False
    wanted = role_name.casefold()
    return any(role.name.casefold() == wanted for role in member.roles)


def is_staff(member: discord.Member | None, staff_role_ids: list[int]) -> bool:
    if member is None or not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator:
        return True
    allowed = set(staff_role_ids)
    return any(role.id in allowed for role in member.roles)


def is_host_or_staff(member: discord.Member | None, test: dict[str, Any], staff_role_ids: list[int]) -> bool:
    if member is None:
        return False
    if member.id == int(test["host_id"]):
        return True
    return is_staff(member, staff_role_ids)


def type_label(test_type: str) -> str:
    return TYPE_LABELS.get(test_type, test_type)


def format_platforms(platforms: Any) -> str:
    if not platforms:
        return "—"
    if isinstance(platforms, str):
        return platforms
    return ", ".join(platforms)


def format_time(unix: int | None, style: str = "F") -> str:
    if not unix:
        return "—"
    return f"{discord_timestamp(int(unix), style)} ({discord_timestamp(int(unix), 'R')})"


def participant_mentions(rows: list[dict[str, Any]], *, limit: int = 20) -> str:
    if not rows:
        return "None yet"
    mentions = [f"<@{r['user_id']}>" for r in rows[:limit]]
    extra = len(rows) - limit
    text = ", ".join(mentions)
    if extra > 0:
        text += f" (+{extra} more)"
    return text


def test_embed(
    test: dict[str, Any],
    participants: list[dict[str, Any]] | None = None,
    *,
    kind: str = "ticket",
) -> discord.Embed:
    """Build a structured embed for tickets, announcements, or listings."""
    ttype = test["test_type"]
    title_prefix = {
        "ticket": "Test Request",
        "announce": "Test Announcement",
        "listing": "Active Test" if test.get("status") == "active" else "Upcoming Test",
        "ended": "Ended Test",
    }.get(kind, "Test")
    if test.get("status") == "ended" and kind == "listing":
        title_prefix = "Ended Test"
    embed = discord.Embed(
        title=f"{title_prefix} · {type_label(ttype)} · {test['test_id']}",
        color=TYPE_COLORS.get(ttype, discord.Color.blurple()),
        description=test.get("looking_for") or "",
    )
    embed.add_field(name="Status", value=STATUS_LABELS.get(test.get("status"), test.get("status")), inline=True)
    embed.add_field(name="Host", value=f"<@{test['host_id']}> (`{test['host_id']}`)", inline=True)
    embed.add_field(name="Game", value=f"[{test['game_name']}]({test['game_link']})", inline=True)
    embed.add_field(name="Game Link", value=test["game_link"], inline=False)
    embed.add_field(name="Looking For", value=test["looking_for"] or "—", inline=False)
    embed.add_field(name="Requirements", value=test["requirements"] or "—", inline=False)
    embed.add_field(name="Platforms", value=format_platforms(test.get("platforms")), inline=True)
    cap = test.get("tester_count") or "Unlimited"
    current = len(participants or [])
    embed.add_field(name="Testers", value=f"{current} / {cap}", inline=True)
    prize = int(test.get("per_tester_payment") or 0)
    embed.add_field(
        name="Prize / reward",
        value=f"{prize} Robux per tester" if prize else "None (volunteer)",
        inline=True,
    )
    embed.add_field(name="Start", value=format_time(test.get("start_unix")), inline=False)
    embed.add_field(name="End / deadline", value=format_time(test.get("end_unix")), inline=False)
    if test.get("duration_minutes"):
        hours, minutes = divmod(int(test["duration_minutes"]), 60)
        dur = f"{hours}h {minutes}m" if hours else f"{minutes}m"
        embed.add_field(name="Duration", value=dur, inline=True)
    if test.get("timezone"):
        embed.add_field(name="Host time zone", value=test["timezone"], inline=True)
    extras = []
    if test.get("instant"):
        extras.append(f"Instant Testing (+{test.get('instant_fee') or 0} Robux)")
    if test.get("mod_list"):
        extras.append(f"Moderator List Creation (+{test.get('mod_list_fee') or 0} Robux)")
    if int(test.get("type_fee") or 0):
        extras.append(f"VIP Test fee (+{int(test['type_fee'])} Robux)")
    if extras:
        embed.add_field(name="Additional services", value="\n".join(extras), inline=False)
    if ttype != "volunteer":
        embed.add_field(
            name="Host payment total",
            value=f"{int(test.get('total_payment') or 0)} Robux",
            inline=True,
        )
    if kind in {"announce", "listing", "ticket"}:
        embed.add_field(
            name="How to join",
            value="Use the **Join Test** button or `/test-join test_id:" + test["test_id"] + "`.",
            inline=False,
        )
    if participants is not None:
        embed.add_field(name="Participants", value=participant_mentions(participants), inline=False)
    embed.set_footer(text=f"Test ID: {test['test_id']}")
    return embed
