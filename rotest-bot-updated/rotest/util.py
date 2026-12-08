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
    return any(role.id in allowed and member.top_role >= role for role in member.guild.roles)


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
    status = test.get("status")
    game = test["game_name"]
    paid = ttype != "volunteer"
    if kind == "listing" and status == "upcoming":
        embed = discord.Embed(title=game, color=discord.Color.gold())
        embed.add_field(name="Starts", value=format_time(test.get("start_unix")))
        embed.add_field(name="Platforms", value=format_platforms(test.get("platforms")))
        return embed

    embed = discord.Embed(title=game, url=test["game_link"], color=TYPE_COLORS.get(ttype, discord.Color.blurple()))
    if kind == "ticket":
        embed.description = f"**{type_label(ttype)}** · {STATUS_LABELS.get(status, status)}"
    if paid:
        reward = int(test.get("per_tester_payment") or 0)
        embed.add_field(name="Reward", value=f"**{reward:,} Robux** per tester")
        embed.add_field(name="Tester limit", value=str(test.get("tester_count") or "Unlimited"))
        embed.add_field(name="Reward requirements", value=test.get("requirements") or "—", inline=False)
    embed.add_field(name="Looking For", value=test.get("looking_for") or "—", inline=False)
    if paid:
        embed.add_field(name="Starts", value=format_time(test.get("start_unix")))
        if status in {"upcoming", "active"}:
            embed.add_field(name="Closes", value=format_time(test.get("end_unix"), "R"))
    embed.add_field(name="Platforms", value=format_platforms(test.get("platforms")))
    embed.add_field(name="Developer", value=f"<@{test['host_id']}>")
    if kind == "ticket" and paid:
        embed.add_field(name="Total due", value=f"**{int(test.get('total_payment') or 0):,} Robux**")
        if test.get("mod_list"):
            embed.add_field(name="Paid service", value="We’ll choose who to reward for you", inline=False)
    if kind == "listing" and status == "active":
        embed.add_field(name="Participants", value=str(len(participants or [])))
    embed.set_footer(text=test["test_id"])
    return embed
