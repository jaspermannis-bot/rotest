"""/profile command."""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

import io

from rotest import features, images, ops
from rotest import resume as resume_mod
from rotest.bot import RoTestBot
from rotest.ledger import Reward, totals_from_rewards
from rotest.util import is_staff


class ProfileCog(commands.Cog):
    def __init__(self, bot: RoTestBot):
        self.bot = bot

    @app_commands.command(name="profile", description="Show testing history and Robux totals")
    @app_commands.describe(user="Staff may look up another member. Everyone else can only view their own profile.")
    async def profile(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        target = user or interaction.user
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        if user is not None and user.id != interaction.user.id and not is_staff(member, self.bot.cfg.staff_role_ids):
            await interaction.response.send_message("You can only view your own profile.", ephemeral=True)
            return
        await self.bot.db.upsert_user(target.id, target.display_name)
        record = await self.bot.db.get_user(target.id) or {}
        counts = await self.bot.db.completion_counts(target.id)
        history = await self.bot.db.completion_history(target.id)
        rows = await self.bot.db.list_rewards(target.id)
        rewards = [
            Reward(
                reward_id=r["reward_id"],
                test_id=r["test_id"],
                user_id=int(r["user_id"]),
                amount=int(r["amount"]),
                pending=int(r["pending"]),
                paid=int(r["paid"]),
            )
            for r in rows
        ]
        totals = totals_from_rewards(rewards)
        role_name = self.bot.cfg.active_tester_role_name
        if record.get("active_tester_awarded"):
            status = f"{role_name} (awarded)"
            if record.get("role_grant_pending"):
                status += " — Discord role grant is pending (check bot permissions)"
        else:
            remaining = max(0, self.bot.cfg.completions_for_active_tester - counts["total"])
            status = f"Not yet awarded ({remaining} more completed test(s) needed)"
        history_lines = [
            f"`{h['test_id']}` · {h['test_type']} · {h['game_name']} · {h['completed_at'][:10]}"
            for h in history
        ] or ["No completed tests yet."]
        embed = discord.Embed(
            title=f"Tester profile · {target.display_name}",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="User", value=f"{target.mention} (`{target.id}`)", inline=False)
        embed.add_field(name="Volunteer Tests completed", value=str(counts["volunteer"]), inline=True)
        embed.add_field(name="Paid Tests completed", value=str(counts["paid"]), inline=True)
        embed.add_field(name="VIP Tests completed", value=str(counts["vip"]), inline=True)
        embed.add_field(name="Total tests completed", value=str(counts["total"]), inline=True)
        embed.add_field(name="Tester status", value=status, inline=False)
        embed.add_field(name="Robux earned (total)", value=f"{totals['earned']} Robux", inline=True)
        embed.add_field(name="Pending payment", value=f"{totals['pending']} Robux", inline=True)
        embed.add_field(name="Already paid", value=f"{totals['paid']} Robux", inline=True)
        embed.add_field(name="Recent history", value="\n".join(history_lines[:15]), inline=False)
        badges = features.labels(self.bot.cfg, await self.bot.db.list_achievements(target.id))
        embed.add_field(name=f"{self.bot.cfg.emoji('achievements')} Achievements".strip(), value=", ".join(badges) or "None yet", inline=False)
        embed.set_footer(text="Totals are calculated from verified completion and payment records.")
        stats = await profile_stats(self.bot, target.id)
        card = discord.File(io.BytesIO(images.profile_card(target.display_name, stats, badges)), filename="profile.png")
        embed.set_image(url="attachment://profile.png")
        await interaction.response.send_message(embed=embed, file=card, view=ResumeView(self.bot, target), ephemeral=True)

    @app_commands.command(name="resume", description="Tester résumé card + downloadable .md")
    @app_commands.describe(user="Tester (default: you)")
    async def resume(self, interaction: discord.Interaction, user: discord.User | None = None) -> None:
        embed, files = await resume_mod.build(self.bot, user or interaction.user)
        await interaction.response.send_message(embed=embed, files=files, ephemeral=True)


async def profile_stats(bot: RoTestBot, user_id: int) -> dict:
    m = await features.metrics(bot.db, user_id, bot.cfg.default_timezone)
    board = await ops.leaderboard(bot.db, "earned", bot.cfg.default_timezone, limit=10_000)
    pos = next((i for i, (uid, _) in enumerate(board, 1) if uid == user_id), None)
    return {"tests": m["tests"], "earned": m["earned"], "streak": m["streak"], "position": pos,
            "platforms": await bot.db.tester_platforms(user_id)}


class ResumeView(discord.ui.View):
    def __init__(self, bot: RoTestBot, target: discord.abc.User):
        super().__init__(timeout=600)
        self.bot, self.target = bot, target

    @discord.ui.button(label="Resume", style=discord.ButtonStyle.primary)
    async def resume_btn(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        embed, files = await resume_mod.build(self.bot, self.target)
        await interaction.response.send_message(embed=embed, files=files, ephemeral=True)


async def setup(bot: RoTestBot) -> None:
    await bot.add_cog(ProfileCog(bot))
