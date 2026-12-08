"""Slash command that starts the test-request wizard."""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from rotest.bot import RoTestBot
from rotest.wizard import RequestDraft, WizardView, render, step_embed


class RequestsCog(commands.Cog):
    def __init__(self, bot: RoTestBot):
        self.bot = bot

    @app_commands.command(name="test-request", description="Submit a Volunteer, Paid, or VIP game testing request")
    async def test_request(self, interaction: discord.Interaction) -> None:
        await start_request(interaction, self.bot)


async def start_request(interaction: discord.Interaction, bot: RoTestBot) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Use this command in the testing server.", ephemeral=True)
        return
    await bot.db.upsert_user(interaction.user.id, interaction.user.display_name)
    draft = RequestDraft(
        user_id=interaction.user.id,
        username=interaction.user.display_name,
        timezone=bot.cfg.default_timezone,
        step="type",
    )
    previous = bot.drafts.get(interaction.user.id)
    if previous and previous.view:
        previous.view.stop()
    bot.drafts[interaction.user.id] = draft
    await render(interaction, bot, draft, first=True)


async def setup(bot: RoTestBot) -> None:
    await bot.add_cog(RequestsCog(bot))
