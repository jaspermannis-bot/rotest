"""Staff commands to list weekly pending Robux and mark them paid."""

from __future__ import annotations

import io

import discord
from discord import app_commands
from discord.ext import commands

from rotest import features, notify
from rotest.bot import RoTestBot
from rotest.ledger import LedgerError, apply_payment, totals_from_rewards
from rotest.listings import log_action
from rotest.payouts import (
    PayoutError,
    csv_lines,
    isoformat_utc,
    parse_user_ids,
    parse_week,
    reward_from_row,
)
from rotest.util import is_staff


class PaymentsCog(commands.Cog):
    def __init__(self, bot: RoTestBot):
        self.bot = bot

    def _require_staff(self, interaction: discord.Interaction) -> bool:
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        return is_staff(member, self.bot.cfg.staff_role_ids)

    async def _dm_paid(self, user_id: int, test_id: str, amount: int, fee: int) -> None:
        test = await self.bot.db.get_test(test_id) or {}
        await notify.send_dm(self.bot, user_id, "paid", amount=amount, test_id=test_id,
                             game=test.get("game_name"), fee=fee)

    async def _week_rows(self, week: str | None, user_ids: list[int] | None = None) -> tuple[list[dict], str]:
        start, end, label = parse_week(week, tz_name=self.bot.cfg.default_timezone)
        rows = await self.bot.db.list_pending_rewards(
            since_iso=isoformat_utc(start),
            until_iso=isoformat_utc(end),
            user_ids=user_ids or None,
        )
        return rows, label

    @app_commands.command(name="payout-list", description="Export pending Robux rewards for a payout week (staff)")
    @app_commands.describe(week="ISO week like 2026-W48, a date, current, or last. Default: current week (IST).")
    async def payout_list(self, interaction: discord.Interaction, week: str | None = None) -> None:
        if not self._require_staff(interaction):
            await interaction.response.send_message("Only staff can view the payout list.", ephemeral=True)
            return
        try:
            rows, label = await self._week_rows(week)
        except PayoutError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        total = sum(int(r["pending"]) for r in rows)
        embed = discord.Embed(
            title=f"Weekly payout list · {label}",
            color=discord.Color.gold(),
            description=f"**{len(rows)}** pending reward(s) · **{total}** Robux still pending.",
        )
        preview = rows[:15]
        if preview:
            embed.add_field(
                name="Preview",
                value="\n".join(
                    f"`{r['reward_id']}` · `{r['test_id']}` · <@{r['user_id']}> · {r['pending']} Robux"
                    for r in preview
                ) + ("" if len(rows) <= 15 else f"\n…and {len(rows) - 15} more in the CSV."),
                inline=False,
            )
        else:
            embed.add_field(name="Preview", value="No pending rewards in this week.", inline=False)
        embed.set_footer(text="Week starts Monday 00:00 in the configured default time zone (IST).")
        csv_file = discord.File(
            io.BytesIO(csv_lines(rows).encode("utf-8")),
            filename=f"payout-{label}.csv",
        )
        await interaction.response.send_message(embed=embed, file=csv_file, ephemeral=True)

    @app_commands.command(
        name="mark-paid-batch",
        description="Mark a week's pending rewards as paid (all, or selected users). Staff only.",
    )
    @app_commands.describe(
        week="ISO week like 2026-W48, a date, current, or last. Default: current week (IST).",
        user="Optional: pay only this tester's pending rewards in the week",
        users="Optional: extra user IDs or mentions, comma or space separated",
    )
    async def mark_paid_batch(
        self,
        interaction: discord.Interaction,
        week: str | None = None,
        user: discord.User | None = None,
        users: str | None = None,
    ) -> None:
        if not self._require_staff(interaction):
            await interaction.response.send_message("Only staff can mark Robux as paid.", ephemeral=True)
            return
        try:
            user_ids = parse_user_ids(user, users) or None
            rows, label = await self._week_rows(week, user_ids)
        except PayoutError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        if not rows:
            await interaction.response.send_message(
                f"No pending rewards to pay for week **{label}**.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        paid_rows = []
        failures = []
        for row in rows:
            reward = reward_from_row(row)
            try:
                result = apply_payment(reward)
            except LedgerError as exc:
                failures.append(f"`{reward.reward_id}`: {exc}")
                continue
            payment_id = await self.bot.db.next_id("payments", "PAY")
            await self.bot.db.update_reward_balances(
                result.reward.reward_id, result.reward.pending, result.reward.paid
            )
            await self.bot.db.add_payment(
                payment_id,
                result.reward.reward_id,
                reward.test_id,
                reward.user_id,
                result.amount_paid,
                interaction.user.id,
            )
            await self.bot.db.add_audit(
                "mark_paid_batch",
                interaction.user.id,
                "reward",
                result.reward.reward_id,
                {
                    "test_id": reward.test_id,
                    "user_id": reward.user_id,
                    "amount": result.amount_paid,
                    "payment_id": payment_id,
                    "week": label,
                },
            )
            paid_rows.append((reward, result, payment_id))
            await self._dm_paid(reward.user_id, reward.test_id, result.amount_paid, int(row.get("fee") or 0))
        total = sum(item[1].amount_paid for item in paid_rows)
        embed = discord.Embed(
            title=f"Batch payment recorded · {label}",
            color=discord.Color.green(),
            description=f"Marked **{len(paid_rows)}** reward(s) as paid · **{total}** Robux.",
        )
        if paid_rows:
            embed.add_field(
                name="Paid",
                value="\n".join(
                    f"`{r.reward_id}` · `{r.test_id}` · <@{r.user_id}> · {res.amount_paid} Robux"
                    for r, res, _ in paid_rows[:15]
                ),
                inline=False,
            )
        if failures:
            embed.add_field(name="Skipped", value="\n".join(failures[:10]), inline=False)
        embed.set_footer(text=f"Confirmed by {interaction.user} ({interaction.user.id})")
        await log_action(self.bot, embed=embed)
        file, url = features.banner_file("payouts")
        embed.set_image(url=url)
        await interaction.followup.send(embed=embed, file=file, ephemeral=True)

    @app_commands.command(name="mark-paid", description="Mark a pending Robux reward as paid (staff only)")
    @app_commands.describe(
        user="Tester to pay",
        amount="Robux amount to mark paid",
        test_id="Test ID the reward came from",
    )
    async def mark_paid(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        amount: int,
        test_id: str,
    ) -> None:
        if not self._require_staff(interaction):
            await interaction.response.send_message("Only staff can mark Robux as paid.", ephemeral=True)
            return
        row = await self.bot.db.get_reward(test_id, user.id)
        if not row:
            await interaction.response.send_message(
                f"No reward exists for {user.mention} on `{test_id}`.", ephemeral=True
            )
            return
        reward = reward_from_row(row)
        try:
            result = apply_payment(reward, amount)
        except LedgerError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        payment_id = await self.bot.db.next_id("payments", "PAY")
        await self.bot.db.update_reward_balances(
            result.reward.reward_id, result.reward.pending, result.reward.paid
        )
        await self.bot.db.add_payment(
            payment_id, result.reward.reward_id, test_id, user.id, result.amount_paid, interaction.user.id
        )
        await self.bot.db.add_audit(
            "mark_paid",
            interaction.user.id,
            "reward",
            result.reward.reward_id,
            {"test_id": test_id, "user_id": user.id, "amount": result.amount_paid, "payment_id": payment_id},
        )
        await self._dm_paid(user.id, test_id, result.amount_paid, int(row.get("fee") or 0))
        all_rewards = await self.bot.db.list_rewards(user.id)
        totals = totals_from_rewards([reward_from_row(r) for r in all_rewards])
        embed = discord.Embed(
            title="Payment recorded",
            color=discord.Color.green(),
            description=(
                f"Marked **{result.amount_paid} Robux** as paid for {user.mention} on `{test_id}`.\n"
                f"Payment ID: `{payment_id}`"
            ),
        )
        embed.add_field(name="Reward remaining pending", value=f"{result.remaining_pending} Robux", inline=True)
        embed.add_field(name="Paid on this reward", value=f"{result.reward_paid_total} Robux", inline=True)
        embed.add_field(name="User pending total", value=f"{totals['pending']} Robux", inline=True)
        embed.add_field(name="User paid total", value=f"{totals['paid']} Robux", inline=True)
        embed.set_footer(text=f"Confirmed by {interaction.user} ({interaction.user.id})")
        await log_action(self.bot, embed=embed)
        file, url = features.banner_file("payouts")
        embed.set_image(url=url)
        await interaction.response.send_message(embed=embed, file=file, ephemeral=True)


async def setup(bot: RoTestBot) -> None:
    await bot.add_cog(PaymentsCog(bot))
