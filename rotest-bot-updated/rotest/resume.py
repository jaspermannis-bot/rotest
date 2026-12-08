"""Tester résumé: summary counts + downloadable Markdown, built from completions/rewards."""

from __future__ import annotations

import io
from typing import Any

import discord

TYPE_NAMES = {"paid": "Paid", "vip": "Paid (VIP)", "private": "Paid (VIP)", "volunteer": "Volunteer"}


def summarize(rows: list[dict[str, Any]]) -> dict[str, int]:
    paid = sum(1 for r in rows if r["test_type"] in {"paid", "vip", "private"})
    vol = sum(1 for r in rows if r["test_type"] == "volunteer")
    return {"total": len(rows), "paid": paid, "voluntary": vol, "earned": sum(int(r.get("earned") or 0) for r in rows)}


def summary_line(name: str, s: dict[str, int]) -> str:
    return f"{name} · RoTest — Attributed tests: {s['total']} · Paid: {s['paid']} · Voluntary: {s['voluntary']}"


def markdown(name: str, user_id: int, rows: list[dict[str, Any]], host_names: dict[int, str] | None = None,
             badges: list[str] | None = None) -> str:
    s = summarize(rows)
    hosts = host_names or {}
    out = [f"# Tester Résumé — {name}", "", f"- Discord ID: {user_id}", f"- {summary_line(name, s)}",
           f"- Total earnings: {s['earned']} Robux", "", "| # | Game | Host (dev) | Type | Date | Earnings (Robux) |",
           "| --- | --- | --- | --- | --- | --- |"]
    for i, r in enumerate(rows, 1):
        host = hosts.get(int(r["host_id"])) or str(r["host_id"])
        game = str(r["game_name"]).replace("|", "/")
        out.append(f"| {i} | {game} | {host} | {TYPE_NAMES.get(r['test_type'], r['test_type'])} | "
                   f"{str(r['completed_at'])[:10]} | {int(r.get('earned') or 0)} |")
    if not rows:
        out.append("| — | No completed tests yet | | | | |")
    out += ["", "## Achievements", ""] + ([f"- {b}" for b in badges] if badges else ["- None yet"])
    return "\n".join(out) + "\n"


async def build(bot: Any, user: discord.abc.User) -> tuple[discord.Embed, discord.File]:
    rows = await bot.db.resume_rows(user.id)
    hosts: dict[int, str] = {}
    for hid in {int(r["host_id"]) for r in rows}:
        rec = await bot.db.get_user(hid) or {}
        hosts[hid] = rec.get("username") or str(hid)
    name = getattr(user, "display_name", None) or str(user)
    s = summarize(rows)
    embed = discord.Embed(title="Tester Résumé", description=summary_line(user.mention, s), color=discord.Color.blurple())
    embed.add_field(name="Total earnings", value=f"{s['earned']} Robux", inline=True)
    recent = [f"{r['game_name']} · {TYPE_NAMES.get(r['test_type'], r['test_type'])} · {str(r['completed_at'])[:10]}"
              for r in rows[-5:]]
    embed.add_field(name="Recent", value="\n".join(recent) or "No completed tests yet.", inline=False)
    embed.set_footer(text="Full résumé attached as Markdown.")
    embed.set_image(url="attachment://banner_resume.png")
    from rotest.features import labels

    badges = labels(bot.cfg, await bot.db.list_achievements(user.id))
    if badges:
        embed.add_field(name=f"{bot.cfg.emoji('achievements')} Achievements".strip(), value=", ".join(badges), inline=False)
    md = markdown(name, user.id, rows, hosts, badges)
    from rotest.features import banner_file

    banner, _ = banner_file("resume")
    return embed, [discord.File(io.BytesIO(md.encode("utf-8")), filename=f"rotest-resume-{user.id}.md"), banner]
