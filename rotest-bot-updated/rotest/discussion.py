"""Test discussion, private reports, and the reward-list controls."""

from __future__ import annotations

import time
from typing import Any

import discord

from rotest.economy import can_join, has_role_id
from rotest.ops import is_blacklisted
from rotest.util import has_experienced_tester, is_staff, is_valid_url

SUMMARY_SECONDS = 3600


def summary_deadline(test: dict) -> int:
    return int(test.get("end_unix") or 0) + (0 if test["test_type"] == "volunteer" else SUMMARY_SECONDS)


def trial_staff_role(bot: Any, guild: discord.Guild) -> discord.Role | None:
    return guild.get_role(bot.cfg.trial_staff_role_id) or discord.utils.get(guild.roles, name="Trial Staff")


def may_make_list(bot: Any, member: discord.Member, test: dict) -> bool:
    if member.id == test["host_id"]:
        return True
    trial = trial_staff_role(bot, member.guild)
    return member.top_role > trial if trial else is_staff(member, bot.cfg.staff_role_ids)


class AnnouncementView(discord.ui.View):
    def __init__(self, bot: Any, test: dict, thread: discord.Thread | None = None) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.test_id = test["test_id"]
        for label, url in (("Play Game", test["game_link"]), ("Roblox Group", bot.cfg.group_url),
                           ("Discussion", thread.jump_url if thread else "")):
            if is_valid_url(url):
                self.add_item(discord.ui.Button(label=label, url=url))
        if test["status"] == "active" or (
            test["status"] == "ended" and test["test_type"] != "volunteer"
            and time.time() < summary_deadline(test)
        ):
            self.add_item(ReportButton(self.test_id))


class ReportButton(discord.ui.Button):
    def __init__(self, test_id: str) -> None:
        super().__init__(label="Submit Tester Report", style=discord.ButtonStyle.primary,
                         custom_id=f"rotest:report:{test_id}")
        self.test_id = test_id

    async def callback(self, interaction: discord.Interaction) -> None:
        from rotest import tickets

        bot = interaction.client
        member = interaction.user
        if not isinstance(member, discord.Member):
            await interaction.response.send_message("Open your report in the testing server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = member.guild
        async with bot.test_lock(self.test_id):
            test = await bot.db.get_test(self.test_id)
            if not test or test["host_id"] == member.id:
                await interaction.followup.send("This report is only for testers.", ephemeral=True)
                return
            now = int(time.time())
            if test["status"] not in {"active", "ended"} or (test.get("end_unix") and now >= summary_deadline(test)):
                await interaction.followup.send("Reports are closed for this test.", ephemeral=True)
                return
            blocked = await is_blacklisted(bot.db, member.id, now) or has_role_id(member, bot.cfg.blacklisted_role_id)
            vip_access = has_role_id(member, bot.cfg.experienced_tester_role_id) or has_experienced_tester(
                member, bot.cfg.experienced_tester_role_name,
            )
            if not can_join(test["test_type"], blocked) or (test["test_type"] == "vip" and not vip_access):
                await interaction.followup.send("You’re unable to submit a report for this test.", ephemeral=True)
                return
            for report in await bot.db.reports_for_test(self.test_id):
                if report["user_id"] == member.id:
                    await interaction.followup.send(f"Your report ticket is <#{report['channel_id']}>.", ephemeral=True)
                    return
            host = guild.get_member(test["host_id"])
            if host is None:
                try:
                    host = await guild.fetch_member(test["host_id"])
                except discord.HTTPException:
                    await interaction.followup.send("I couldn’t give the developer access. Ask staff for help.", ephemeral=True)
                    return
            report_id = await bot.db.next_id("tickets", "TK")
            overwrites = tickets.ticket_overwrites(guild, member, bot.cfg.staff_role_ids)
            overwrites[host] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True,
                manage_messages=True,
            )
            parent = tickets.ticket_parent(bot, guild)
            category = parent if isinstance(parent, discord.CategoryChannel) else getattr(parent, "category", None)
            channel = None
            try:
                channel = await guild.create_text_channel(
                    f"report-{self.test_id.lower()}-{report_id.lower()}", category=category, overwrites=overwrites,
                )
                msg = await channel.send(
                    f"{member.mention}, post your report for **{discord.utils.escape_markdown(test['game_name'])}** here. "
                    "Include what you tested, steps to reproduce any bugs, and screenshots or video if you have them. "
                    f"{host.mention} can review your report in this ticket.",
                    allowed_mentions=discord.AllowedMentions(users=[member, host], roles=False, everyone=False),
                )
            except discord.HTTPException:
                if channel:
                    try:
                        await channel.delete(reason="Report setup failed")
                    except discord.HTTPException:
                        pass
                await interaction.followup.send("I couldn’t open your report ticket. Ask staff for help.", ephemeral=True)
                return
            ticket = await bot.db.create_ticket(report_id, "report", member.id, test_id=self.test_id, status="open")
            await bot.db.update_ticket(report_id, channel_id=channel.id, message_id=msg.id)
            view = tickets.TicketView(bot, ticket["ticket_id"], "report")
            await bot.db.upsert_user(member.id, member.display_name)
            if not await bot.db.is_participant(self.test_id, member.id):
                await bot.db.add_participant(self.test_id, member.id)
            try:
                await msg.edit(view=view)
            except discord.HTTPException:
                pass
        from rotest.features import update_board

        await interaction.followup.send(f"Your report ticket is {channel.mention}.", ephemeral=True)
        await update_board(bot)


class RewardListView(discord.ui.View):
    def __init__(self, test_id: str) -> None:
        super().__init__(timeout=None)
        self.add_item(RewardListButton(test_id))


class RewardListButton(discord.ui.Button):
    def __init__(self, test_id: str) -> None:
        super().__init__(label="Create List", style=discord.ButtonStyle.primary,
                         custom_id=f"rotest:rewards:{test_id}")
        self.test_id = test_id

    async def callback(self, interaction: discord.Interaction) -> None:
        test = await interaction.client.db.get_test(self.test_id)
        if not test or not isinstance(interaction.user, discord.Member) or not may_make_list(
            interaction.client, interaction.user, test,
        ):
            await interaction.response.send_message("Only the developer and staff can make this list.", ephemeral=True)
            return
        if test["status"] != "ended" or time.time() < summary_deadline(test):
            await interaction.response.send_message("The list opens after the summary window closes.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        reports = await interaction.client.db.reports_for_test(self.test_id)
        links = " ".join(f"<#{report['channel_id']}>" for report in reports[:20])
        text = "Choose the testers who met the reward requirements."
        if links:
            text += f"\n\nReports: {links}"
        await interaction.followup.send(
            text, view=RewardPicker(self.test_id, test.get("tester_count") or 25), ephemeral=True,
        )


class RewardPicker(discord.ui.View):
    def __init__(self, test_id: str, limit: int) -> None:
        super().__init__(timeout=600)
        self.test_id = test_id
        self.eligible.max_values = min(25, int(limit))

    @discord.ui.select(cls=discord.ui.UserSelect, placeholder="Choose eligible testers")
    async def eligible(self, interaction: discord.Interaction, select: discord.ui.UserSelect) -> None:
        manager = interaction.client.get_cog("ManageCog")
        await manager.finish_test(interaction, self.test_id, selected={user.id for user in select.values})

    @discord.ui.button(label="No eligible testers", style=discord.ButtonStyle.secondary)
    async def empty(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        manager = interaction.client.get_cog("ManageCog")
        await manager.finish_test(interaction, self.test_id, selected=set())


async def ensure_discussion(bot: Any, test: dict, source: discord.TextChannel) -> discord.Thread:
    key = f"discussion:{test['test_id']}"
    thread_id = await bot.db.get_kv(key)
    if thread_id:
        thread = source.guild.get_thread(int(thread_id))
        if thread is None:
            try:
                thread = await bot.fetch_channel(int(thread_id))
            except discord.NotFound:
                thread = None
        if isinstance(thread, discord.Thread):
            return thread

    guild = source.guild
    host = guild.get_member(test["host_id"]) or await guild.fetch_member(test["host_id"])
    overwrites = source.overwrites
    for target in {*overwrites, guild.default_role}:
        rule = overwrites.get(target, discord.PermissionOverwrite())
        rule.update(send_messages=False, send_messages_in_threads=True, create_public_threads=False,
                    create_private_threads=False)
        overwrites[target] = rule
    overwrites[host] = discord.PermissionOverwrite(view_channel=True, read_message_history=True,
                                                    send_messages_in_threads=True)
    overwrites[guild.me] = discord.PermissionOverwrite(
        view_channel=True, read_message_history=True, send_messages=True, send_messages_in_threads=True,
        create_public_threads=True, manage_threads=True, manage_channels=True,
    )
    parent = await guild.create_text_channel(
        f"discussion-{test['test_id'].lower()}", category=source.category, overwrites=overwrites,
    )
    starter = await parent.send(f"Discussion for **{discord.utils.escape_markdown(test['game_name'])}**.")
    thread = await starter.create_thread(name=test["game_name"][:100], auto_archive_duration=1440)
    await bot.db.set_kv(key, str(thread.id))
    body = f"Hosted by {host.mention}. Share quick notes and questions here."
    if test["test_type"] != "volunteer":
        body += f" Your summary is due <t:{summary_deadline(test)}:R>. Use **Submit Tester Report** on the announcement for your full report."
    await thread.send(body, allowed_mentions=discord.AllowedMentions.none())
    return thread


async def update_discussion(bot: Any, test: dict, thread: discord.Thread, now: int) -> None:
    if test["status"] not in {"ended", "completed", "cancelled"}:
        return
    deadline = summary_deadline(test)
    volunteer = test["test_type"] == "volunteer"
    key = f"discussion-closed:{test['test_id']}"
    if await bot.db.get_kv(key):
        return
    if test["status"] == "ended" and now < deadline:
        if thread.archived:
            await thread.edit(archived=False)
        notice_key = f"summary-notice:{test['test_id']}"
        if not await bot.db.get_kv(notice_key):
            await thread.send(f"Testing is over. Post your summary by <t:{deadline}:t> (<t:{deadline}:R>).")
            await bot.db.set_kv(notice_key, "1")
        return
    parent = thread.parent
    if not isinstance(parent, discord.TextChannel):
        return
    guild = thread.guild
    trial = trial_staff_role(bot, guild)
    overwrites = parent.overwrites
    for target, rule in overwrites.items():
        if target.id not in {test["host_id"], guild.me.id}:
            rule.send_messages_in_threads = False
    staff_roles = [role for role in guild.roles if trial and role > trial and not role.managed]
    if not trial:
        staff_roles = [role for role in guild.roles if role.id in bot.cfg.staff_role_ids]
    for role in staff_roles:
        rule = overwrites.setdefault(role, discord.PermissionOverwrite())
        rule.update(view_channel=True, read_message_history=True, send_messages_in_threads=True)
    await parent.edit(overwrites=overwrites, reason="Testing and summaries have closed")
    if thread.archived:
        await thread.edit(archived=False)
    if not volunteer and test["status"] == "ended":
        await thread.send(
            embed=discord.Embed(
                title="Reward List Needed",
                description="The summary window is closed. The developer or staff can review reports and create the list.",
                color=discord.Color.gold(),
            ),
            view=RewardListView(test["test_id"]),
        )
    elif volunteer:
        await thread.send("This volunteer test is closed.")
    await bot.db.set_kv(key, "1")
