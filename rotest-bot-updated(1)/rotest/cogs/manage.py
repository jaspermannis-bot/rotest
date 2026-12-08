"""Approve, edit, complete, cancel, join, leave, and inspect tests."""

from __future__ import annotations

import time
from datetime import datetime, timezone

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands

from rotest.bot import RoTestBot
from rotest import features, notify, ops, review, tickets as tickets_mod
from rotest.economy import EconomyError, has_role_id, lock_time, tester_payout
from rotest.ledger import LedgerError, create_reward
from rotest.listings import log_action, notify_participants, refresh_test_messages
from rotest.participation import join_test, leave_test
from rotest.pricing import PricingError, validate_per_tester_payment, validate_tester_count
from rotest.roles import apply_completion
from rotest.scheduling import ScheduleError, compute_end, parse_local_datetime, to_unix
from rotest.util import (
    UserFacingError,
    has_experienced_tester,
    is_host_or_staff,
    is_staff,
    is_valid_url,
    test_embed,
    type_label,
)

NOTIFY_FIELDS = {"requirements", "prize", "deadline", "max_testers"}
EDITABLE = {
    "requirements": "requirements",
    "looking_for": "looking_for",
    "game_link": "game_link",
    "prize": "per_tester_payment",
    "deadline": "end_unix",
    "max_testers": "tester_count",
}


async def _get_open_test(bot: RoTestBot, test_id: str) -> dict:
    test = await bot.db.get_test(test_id)
    if not test:
        raise UserFacingError(f"Unknown test ID `{test_id}`.")
    return test


async def try_grant_active_tester(bot: RoTestBot, guild: discord.Guild | None, user_id: int) -> str:
    await bot.db.set_role_award(user_id, awarded=True, pending_grant=True)
    if guild is None:
        return "stored (no guild available to assign the role)"
    role = discord.utils.get(guild.roles, name=bot.cfg.active_tester_role_name)
    if role is None:
        return f"stored, but the `{bot.cfg.active_tester_role_name}` role was not found"
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except discord.NotFound:
        return "stored, but the member is not in this server"
    try:
        await member.add_roles(role, reason="Completed 5 tests — Active Tester awarded once")
    except discord.Forbidden:
        return "stored, but I lack permission to assign the role"
    await bot.db.set_role_award(user_id, awarded=True, pending_grant=False)
    await notify.active_tester_awarded(bot, user_id)
    return "assigned"


class ManageCog(commands.Cog):
    def __init__(self, bot: RoTestBot):
        self.bot = bot

    def _staff(self, interaction: discord.Interaction) -> bool:
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        return is_staff(member, self.bot.cfg.staff_role_ids)

    def _host_or_staff(self, interaction: discord.Interaction, test: dict) -> bool:
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        return is_host_or_staff(member, test, self.bot.cfg.staff_role_ids)

    @app_commands.command(name="test-approve", description="Approve a pending test so it is announced and listed")
    @app_commands.describe(test_id="Test ID, for example RT-0001")
    async def test_approve(self, interaction: discord.Interaction, test_id: str) -> None:
        if not self._staff(interaction):
            await interaction.response.send_message("Only staff can approve tests.", ephemeral=True)
            return
        try:
            test = await review.approve_pending_test(self.bot, test_id, interaction.user.id)
            if test.get("ticket_channel_id"):
                await tickets_mod.on_request_reviewed(self.bot, test["ticket_channel_id"], "accepted", interaction.user.id)
            await interaction.response.send_message(f"Approved `{test_id}` as **{test['status']}**.", ephemeral=True)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="test-decline", description="Decline a pending test request (staff)")
    @app_commands.describe(test_id="Test ID", reason="Reason shown to the dev")
    async def test_decline(self, interaction: discord.Interaction, test_id: str, reason: str | None = None) -> None:
        try:
            if not self._staff(interaction):
                raise UserFacingError("Only staff can decline test requests.")
            test = await review.decline_pending_test(self.bot, test_id, interaction.user.id, reason)
            if test.get("ticket_channel_id"):
                await tickets_mod.on_request_reviewed(self.bot, test["ticket_channel_id"], "declined", interaction.user.id, reason)
            await interaction.response.send_message(f"Declined `{test_id}`.", ephemeral=True)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="test-complete", description="Mark a test complete, record testers, and issue pending Robux")
    @app_commands.describe(test_id="Test ID, for example RT-0001")
    async def test_complete(self, interaction: discord.Interaction, test_id: str) -> None:
        await self.finish_test(interaction, test_id)

    async def finish_test(self, interaction: discord.Interaction, test_id: str, *, selected: set[int] | None = None) -> None:
        async with self.bot.test_lock(test_id):
            await self._finish_test(interaction, test_id, selected=selected)

    async def _finish_test(self, interaction: discord.Interaction, test_id: str, *, selected: set[int] | None) -> None:
        from rotest.discussion import may_make_list, summary_deadline

        try:
            test = await _get_open_test(self.bot, test_id)
            if not isinstance(interaction.user, discord.Member) or not may_make_list(self.bot, interaction.user, test):
                raise UserFacingError("Only the developer or staff can create this list.")
            if test["test_type"] != "volunteer" and (test["status"] != "ended" or time.time() < summary_deadline(test)):
                raise UserFacingError("Wait for the one-hour summary window to close.")
            if test["status"] not in {"active", "ended"}:
                raise UserFacingError("Only active or ended tests can be completed.")
            await interaction.response.defer(ephemeral=True)
            participants = await self.bot.db.list_participants(test_id)
            if selected is not None:
                recorded = {int(row["user_id"]) for row in participants}
                if selected - recorded:
                    raise UserFacingError("Choose testers who submitted a report or are already recorded for this test.")
                participants = [row for row in participants if int(row["user_id"]) in selected]
            if test.get("tester_count") and len(participants) > int(test["tester_count"]):
                raise UserFacingError("Choose a reward list within the tester limit using **Create List**.")
            prize = int(test.get("per_tester_payment") or 0)
            guild = interaction.guild
            awarded = []
            fee_lines = {True: [], False: []}
            role_notes = []
            for row in participants:
                uid = int(row["user_id"])
                if await self.bot.db.has_completion(test_id, uid):
                    continue
                user = await self.bot.db.upsert_user(uid)
                counts = await self.bot.db.completion_counts(uid)
                state = apply_completion(
                    total_completed=counts["total"],
                    already_completed_this_test=False,
                    already_awarded=bool((user or {}).get("active_tester_awarded")),
                    threshold=self.bot.cfg.completions_for_active_tester,
                )
                try:
                    await self.bot.db.add_completion(test_id, uid)
                except aiosqlite.IntegrityError:
                    continue
                if prize > 0:
                    gm = guild.get_member(uid) if guild else None
                    active = has_role_id(gm, self.bot.cfg.active_tester_role_id) or bool(
                        gm and any(r.name == self.bot.cfg.active_tester_role_name for r in gm.roles)
                    )
                    payout = tester_payout(prize, active, self.bot.cfg.fees)
                    reward_id = await self.bot.db.next_id("rewards", "RW")
                    try:
                        create_reward(
                            reward_id=reward_id,
                            test_id=test_id,
                            user_id=uid,
                            amount=payout.net,
                            already_exists=bool(await self.bot.db.get_reward(test_id, uid)),
                        )
                        await self.bot.db.create_reward_row(
                            reward_id, test_id, uid, payout.net, gross=payout.gross, fee=payout.fee
                        )
                        fee_lines[active].append(
                            f"<@{uid}> · {payout.gross:,} − {payout.pct}% ({payout.fee:,}) = **{payout.net:,} Robux**"
                        )
                    except (LedgerError, aiosqlite.IntegrityError):
                        pass
                elif test["test_type"] == "volunteer":
                    await ops.volunteer_reduce(self.bot.db, uid, self.bot.cfg.blacklist_volunteer_reduction_days)
                awarded.append(uid)
                if state.awarded_now:
                    note = await try_grant_active_tester(self.bot, interaction.guild, uid)
                    role_notes.append(f"<@{uid}>: {note}")
            for uid in awarded:
                await features.award(self.bot, uid)
            refund = await ops.refund_unused(self.bot.db, test, len(awarded))
            test = await self.bot.db.update_test(test_id, status="completed") or test
            await refresh_test_messages(self.bot, test)
            await self.bot.db.add_audit(
                "test_completed", interaction.user.id, "test", test_id, {"testers": awarded}
            )
            await log_action(
                self.bot,
                embed=discord.Embed(
                    title=f"Test completed · {test_id}",
                    description=f"Completed by <@{interaction.user.id}>. Testers credited: {len(awarded)}.",
                    color=discord.Color.green(),
                ),
            )
            msg = f"Completed `{test_id}`. Recorded {len(awarded)} tester(s)."
            if prize:
                embed = discord.Embed(
                    title="Reward List",
                    description=f"**{test['game_name']}** · {prize:,} Robux offered per tester",
                    color=discord.Color.gold(),
                )
                embed.add_field(
                    name="Join the Roblox Group",
                    value=f"[Open the group]({self.bot.cfg.group_url})",
                    inline=False,
                )
                for active, name in ((True, "Active Testers"), (False, "Normal Testers")):
                    lines = fee_lines[active]
                    if not lines:
                        embed.add_field(name=name, value="No eligible testers", inline=False)
                    for index in range(0, len(lines), 10):
                        embed.add_field(name=name, value="\n".join(lines[index:index + 10]), inline=False)
                thread_id = await self.bot.db.get_kv(f"discussion:{test_id}")
                if thread_id:
                    try:
                        thread = await interaction.guild.fetch_channel(int(thread_id))
                        await thread.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                    except discord.HTTPException:
                        await interaction.followup.send(embed=embed, ephemeral=True)
                else:
                    await interaction.followup.send(embed=embed, ephemeral=True)
            if refund:
                msg += f"\nUnused budget **{refund} Robux** returned to the dev's balance (reusable, no withdrawals)."
            if role_notes:
                msg += "\nActive Tester:\n" + "\n".join(role_notes)
            await interaction.followup.send(msg, ephemeral=True)
        except UserFacingError as exc:
            if interaction.response.is_done():
                await interaction.followup.send(str(exc), ephemeral=True)
            else:
                await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="test-cancel", description="Cancel a test and remove its listings")
    @app_commands.describe(test_id="Test ID", reason="Optional reason shown to participants")
    async def test_cancel(self, interaction: discord.Interaction, test_id: str, reason: str | None = None) -> None:
        try:
            test = await _get_open_test(self.bot, test_id)
            if not self._host_or_staff(interaction, test):
                raise UserFacingError("Only the host or staff can cancel this test.")
            if test["status"] in {"completed", "cancelled"}:
                raise UserFacingError("This test is already closed.")
            await interaction.response.defer(ephemeral=True)
            refunded = await ops.refund_cancelled(self.bot.db, test)
            test = await self.bot.db.update_test(test_id, status="cancelled") or test
            await refresh_test_messages(self.bot, test)
            if refunded:
                await self.bot.db.add_audit("test_refunded", interaction.user.id, "test", test_id, {"amount": refunded})
            text = f"Test `{test_id}` (**{test['game_name']}**) was cancelled."
            if reason:
                text += f" Reason: {reason}"
            await notify_participants(self.bot, test, text)
            await self.bot.db.add_audit("test_cancelled", interaction.user.id, "test", test_id, {"reason": reason})
            await log_action(
                self.bot,
                embed=discord.Embed(title=f"Test cancelled · {test_id}", description=text, color=discord.Color.red()),
            )
            await interaction.followup.send(f"Cancelled `{test_id}`.", ephemeral=True)
        except UserFacingError as exc:
            if interaction.response.is_done():
                await interaction.followup.send(str(exc), ephemeral=True)
            else:
                await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="test-edit", description="Edit a hosted test (host or staff). Updates listings and notifies testers.")
    @app_commands.describe(
        test_id="Test ID",
        field="Field to change",
        value="New value. Deadline uses YYYY-MM-DD HH:MM in the test time zone.",
    )
    @app_commands.choices(
        field=[
            app_commands.Choice(name="Requirements", value="requirements"),
            app_commands.Choice(name="Looking For", value="looking_for"),
            app_commands.Choice(name="Game Link", value="game_link"),
            app_commands.Choice(name="Prize / reward (Robux per tester)", value="prize"),
            app_commands.Choice(name="Deadline / end time", value="deadline"),
            app_commands.Choice(name="Maximum testers", value="max_testers"),
        ]
    )
    async def test_edit(
        self,
        interaction: discord.Interaction,
        test_id: str,
        field: app_commands.Choice[str],
        value: str,
    ) -> None:
        try:
            test = await _get_open_test(self.bot, test_id)
            if not self._host_or_staff(interaction, test):
                raise UserFacingError("Only the host or staff can edit this test.")
            if test["status"] in {"completed", "cancelled"}:
                raise UserFacingError("Closed tests cannot be edited.")
            key = field.value
            column = EDITABLE[key]
            new_value: object = value.strip()
            if not str(new_value):
                raise UserFacingError("New value cannot be empty.")
            if key == "game_link" and not is_valid_url(str(new_value)):
                raise UserFacingError("Game link must be a valid http(s) URL.")
            if key == "prize":
                try:
                    amount = int(str(new_value))
                except ValueError as exc:
                    raise UserFacingError("Prize must be a whole number of Robux.") from exc
                if test["test_type"] == "volunteer" and amount:
                    raise UserFacingError("Volunteer Tests must always remain free.")
                if test["test_type"] != "volunteer":
                    validate_per_tester_payment(amount, self.bot.cfg.price_for(test["test_type"]))
                new_value = amount
            if key == "max_testers":
                try:
                    count = int(str(new_value))
                except ValueError as exc:
                    raise UserFacingError("Maximum testers must be a whole number.") from exc
                if test["test_type"] == "volunteer":
                    if count < 1:
                        raise UserFacingError("Maximum testers must be at least 1.")
                else:
                    validate_tester_count(count, self.bot.cfg.price_for(test["test_type"]))
                current = await self.bot.db.participant_count(test_id)
                if count < current:
                    raise UserFacingError(f"Capacity cannot be below the current participant count ({current}).")
                new_value = count
            if key == "deadline":
                tz_name = test.get("timezone") or self.bot.cfg.default_timezone
                end = parse_local_datetime(str(new_value), tz_name)
                start = datetime.fromtimestamp(int(test["start_unix"]), tz=timezone.utc) if test.get("start_unix") else None
                if start is None:
                    raise UserFacingError("This test has no start time to attach a deadline to.")
                end, minutes = compute_end(start, end=end, tz_name=tz_name)
                updates = {"end_unix": to_unix(end), "duration_minutes": minutes}
            else:
                updates = {column: new_value}
            old = test.get(column if key != "deadline" else "end_unix")
            test = await self.bot.db.update_test(test_id, **updates) or test
            await self.bot.db.record_edit(test_id, interaction.user.id, key, old, updates[column if key != "deadline" else "end_unix"])
            await refresh_test_messages(self.bot, test)
            if key in NOTIFY_FIELDS:
                await notify_participants(
                    self.bot,
                    test,
                    f"Test `{test_id}` (**{test['game_name']}**) was updated: **{field.name}** is now `{new_value}`.",
                )
            await self.bot.db.add_audit("test_edited", interaction.user.id, "test", test_id, {"field": key, "old": old, "new": new_value})
            await log_action(
                self.bot,
                embed=discord.Embed(
                    title=f"Test edited · {test_id}",
                    description=f"<@{interaction.user.id}> changed **{field.name}**.",
                    color=discord.Color.orange(),
                ),
            )
            await interaction.response.send_message(f"Updated **{field.name}** on `{test_id}`.", ephemeral=True)
        except (UserFacingError, PricingError, ScheduleError) as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="test-join", description="Join an upcoming or active test")
    @app_commands.describe(test_id="Test ID")
    async def test_join(self, interaction: discord.Interaction, test_id: str) -> None:
        try:
            member = interaction.user
            msg = await join_test(
                self.bot,
                member,
                test_id,
                channel_id=interaction.channel_id,
                guild_member=member if isinstance(member, discord.Member) else None,
            )
            test = await self.bot.db.get_test(test_id)
            if test:
                await refresh_test_messages(self.bot, test)
            await interaction.response.send_message(msg, ephemeral=True)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="test-leave", description="Leave a test you have joined")
    @app_commands.describe(test_id="Test ID")
    async def test_leave(self, interaction: discord.Interaction, test_id: str) -> None:
        try:
            msg = await leave_test(self.bot, interaction.user, test_id)
            test = await self.bot.db.get_test(test_id)
            if test:
                await refresh_test_messages(self.bot, test)
            await interaction.response.send_message(msg, ephemeral=True)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)

    @app_commands.command(name="test-info", description="Show details for a test ID")
    @app_commands.describe(test_id="Test ID")
    async def test_info(self, interaction: discord.Interaction, test_id: str) -> None:
        try:
            test = await _get_open_test(self.bot, test_id)
            if test["test_type"] == "vip":
                member = interaction.user if isinstance(interaction.user, discord.Member) else None
                allowed = (
                    self._host_or_staff(interaction, test)
                    or has_experienced_tester(member, self.bot.cfg.experienced_tester_role_name)
                    or interaction.channel_id in {test.get("ticket_channel_id"), test.get("announcement_channel_id")}
                )
                if not allowed:
                    raise UserFacingError("VIP Tests are only visible to Experienced Testers, the host, and staff.")
            participants = await self.bot.db.list_participants(test_id)
            embed = test_embed(test, participants, kind="listing")
            if test["test_type"] == "vip":
                embed.title = f"{self.bot.cfg.emoji('vip')} {embed.title}".strip()
                file, url = features.banner_file("vip")
                embed.set_image(url=url)
                await interaction.response.send_message(embed=embed, file=file, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)


async def setup(bot: RoTestBot) -> None:
    await bot.add_cog(ManageCog(bot))
