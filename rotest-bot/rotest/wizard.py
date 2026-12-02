"""Step-by-step /test-request wizard with back/edit, validation, and summary."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

import discord

from rotest.pricing import reward_choices
from rotest.pricing import PricingError, calculate_total, volunteer_breakdown
from rotest.scheduling import (
    MAX_ADVANCE,
    MIN_LEAD,
    ScheduleError,
    compute_end,
    discord_timestamp,
    now_in_tz,
    parse_local_datetime,
    require_paid_window,
    to_unix,
    validate_scheduled_start,
)
from rotest.timezones import TZ_REGIONS, is_valid_tz
from rotest.util import UserFacingError, is_valid_url, type_label

if TYPE_CHECKING:
    from rotest.bot import RoTestBot

PLATFORM_OPTIONS = ("Mobile", "PC", "Console")
DURATION_CHOICES = (30, 60, 90, 120, 180, 240, 360, 480)


@dataclass
class RequestDraft:
    user_id: int
    username: str
    test_type: str | None = None
    game_name: str | None = None
    game_link: str | None = None
    looking_for: str | None = None
    requirements: str | None = None
    platforms: list[str] = field(default_factory=list)
    tester_count: int | None = None
    per_tester_payment: int | None = None
    instant: bool | None = None
    timezone: str | None = None
    start_unix: int | None = None
    end_unix: int | None = None
    duration_minutes: int | None = None
    mod_list: bool | None = None
    step: str = "type"
    return_to_summary: bool = False
    history: list[str] = field(default_factory=list)

    def paid_like(self) -> bool:
        return self.test_type in {"paid", "vip"}


def _cfg_prices(bot: RoTestBot, draft: RequestDraft):
    return bot.cfg.price_for(draft.test_type or "paid")


def breakdown_for(bot: RoTestBot, draft: RequestDraft):
    if draft.test_type == "volunteer":
        return volunteer_breakdown()
    return calculate_total(
        int(draft.tester_count or 0),
        int(draft.per_tester_payment or 0),
        instant=bool(draft.instant),
        mod_list=bool(draft.mod_list),
        cfg=_cfg_prices(bot, draft),
        test_type=draft.test_type or "paid",
    )


def planned_steps(bot: RoTestBot, draft: RequestDraft) -> list[str]:
    steps = ["type"]
    if draft.test_type in {"paid", "vip"}:
        steps += ["testers", "payment", "confirm_payment"]
    steps += ["game", "platforms", "schedule_type"]
    if draft.instant is False:
        steps += ["start"]
    steps += ["duration", "confirm_duration"]
    if draft.test_type == "paid":
        steps.append("mod_list")
    elif draft.test_type == "vip" and bot.cfg.vip_test.mod_list_enabled:
        steps.append("mod_list")
    steps.append("summary")
    return steps


def go_to(bot: RoTestBot, draft: RequestDraft, step: str) -> None:
    draft.history.append(draft.step)
    draft.step = step


def next_step(bot: RoTestBot, draft: RequestDraft) -> str:
    if draft.return_to_summary:
        draft.return_to_summary = False
        return "summary"
    steps = planned_steps(bot, draft)
    if draft.step not in steps:
        return steps[0]
    idx = steps.index(draft.step) + 1
    return steps[idx] if idx < len(steps) else "summary"


def advance(bot: RoTestBot, draft: RequestDraft) -> None:
    go_to(bot, draft, next_step(bot, draft))


def go_back(bot: RoTestBot, draft: RequestDraft) -> None:
    while draft.history:
        prev = draft.history.pop()
        if prev in planned_steps(bot, draft):
            draft.step = prev
            return
    draft.step = "type"


def step_embed(bot: RoTestBot, draft: RequestDraft) -> discord.Embed:
    title = f"Test Request · {type_label(draft.test_type) if draft.test_type else 'Choose type'}"
    color = discord.Color.blurple()
    desc = {
        "type": "Choose a test type. Volunteer Tests are always free.",
        "testers": "Select how many testers you need.",
        "payment": "Pick how many Robux you will pay **each** tester, or enter a custom amount.",
        "confirm_payment": "Confirm the tester count and payment before continuing.",
        "game": "Enter the game details. All fields are required.",
        "platforms": "Select every platform this test supports (one or more).",
        "schedule_type": "Start instantly, or schedule a start up to 2 days ahead.",
        "timezone": (
            "Optional: choose a time zone only for the times you type in this booking. "
            "The default is IST (`Asia/Kolkata`). Viewers never pick a zone — every "
            "posted time uses Discord timestamps (`<t:unix:F>` / `<t:unix:R>`) and shows "
            "in each viewer's own local time."
        ),
        "start": "Enter the start date and time in the input time zone shown below (default IST).",
        "duration": "Choose how long the test should run, or enter a custom duration / end time.",
        "confirm_duration": "Please confirm the start, end, and duration.",
        "mod_list": "Optional Paid Test service: Moderator List Creation adds a fee.",
        "summary": "Review every detail, then confirm to create a ticket. You can still go back and edit.",
    }.get(draft.step, "Continue the request.")
    embed = discord.Embed(title=title, description=desc, color=color)
    if draft.step == "confirm_payment" and draft.paid_like():
        prices = _cfg_prices(bot, draft)
        embed.add_field(name="Testers", value=str(draft.tester_count), inline=True)
        embed.add_field(
            name="Payment per tester",
            value=f"{draft.per_tester_payment} Robux (minimum {prices.min_payment})",
            inline=True,
        )
        embed.add_field(
            name="Tester subtotal",
            value=f"{(draft.tester_count or 0) * (draft.per_tester_payment or 0)} Robux",
            inline=True,
        )
    if draft.step == "timezone":
        embed.add_field(name="Input time zone for this booking", value=draft.timezone or "Asia/Kolkata", inline=False)
    if draft.step in {"start", "duration", "confirm_duration"} and draft.timezone:
        now = now_in_tz(draft.timezone)
        earliest = now + MIN_LEAD
        latest = now + MAX_ADVANCE
        embed.add_field(
            name="Your local window",
            value=(
                f"Time zone: `{draft.timezone}`\n"
                f"Now: {now.strftime('%Y-%m-%d %H:%M')}\n"
                f"Earliest start: {earliest.strftime('%Y-%m-%d %H:%M')}\n"
                f"Latest start: {latest.strftime('%Y-%m-%d %H:%M')}"
            ),
            inline=False,
        )
    if draft.step == "confirm_duration" and draft.start_unix and draft.end_unix:
        embed.add_field(name="Start", value=discord_timestamp(draft.start_unix, "F"), inline=False)
        embed.add_field(name="End", value=discord_timestamp(draft.end_unix, "F"), inline=False)
        hours, minutes = divmod(int(draft.duration_minutes or 0), 60)
        embed.add_field(name="Duration", value=f"{hours}h {minutes}m" if hours else f"{minutes}m", inline=True)
    if draft.step == "mod_list":
        fee = _cfg_prices(bot, draft).mod_list_fee
        embed.add_field(name="Moderator List Creation fee", value=f"{fee} Robux if you choose Yes", inline=False)
    if draft.step == "summary":
        for name, value in summary_fields(bot, draft):
            embed.add_field(name=name, value=value, inline=False)
    return embed


def summary_fields(bot: RoTestBot, draft: RequestDraft) -> list[tuple[str, str]]:
    fields = [
        ("Test type", type_label(draft.test_type or "")),
        ("Requester", f"{draft.username} (`{draft.user_id}`)"),
        ("Game", f"{draft.game_name}\n{draft.game_link}"),
        ("Looking For", draft.looking_for or "—"),
        ("Requirements", draft.requirements or "—"),
        ("Platforms", ", ".join(draft.platforms) or "—"),
    ]
    if draft.paid_like():
        try:
            br = breakdown_for(bot, draft)
        except PricingError as exc:
            br = None
            fields.append(("Payment error", str(exc)))
        if br:
            fields.append(("Testers", str(br.tester_count)))
            fields.append(("Payment per tester", f"{br.per_tester_payment} Robux"))
            fields.append(("Tester subtotal", f"{br.tester_subtotal} Robux"))
            if br.instant_fee:
                fields.append(("Instant Testing fee", f"{br.instant_fee} Robux"))
            if br.mod_list_fee:
                fields.append(("Moderator List Creation fee", f"{br.mod_list_fee} Robux"))
            if br.type_fee:
                fields.append(("VIP Test fee", f"{br.type_fee} Robux"))
            fields.append(("Total amount payable", f"**{br.total} Robux**"))
    else:
        fields.append(("Payment", "Free — Volunteer Tests cannot include paid services."))
    sched = "Instant Testing" if draft.instant else "Scheduled Testing"
    fields.append(("Schedule", sched))
    if draft.start_unix:
        fields.append(("Start", discord_timestamp(draft.start_unix, "F")))
    if draft.end_unix:
        fields.append(("End", discord_timestamp(draft.end_unix, "F")))
    if draft.duration_minutes:
        hours, minutes = divmod(draft.duration_minutes, 60)
        fields.append(("Duration", f"{hours}h {minutes}m" if hours else f"{minutes}m"))
    if draft.timezone:
        fields.append(("Input time zone (times you typed)", draft.timezone))
    fields.append(
        (
            "Displayed times",
            "Posted as Discord timestamps (`<t:unix:F>` / `<t:unix:R>`). Each viewer sees their own local time — nobody else picks a time zone.",
        )
    )
    return fields


def validate_draft(bot: RoTestBot, draft: RequestDraft) -> None:
    if draft.test_type not in {"volunteer", "paid", "vip"}:
        raise UserFacingError("Choose a test type.")
    if draft.test_type == "vip" and not bot.cfg.vip_test.enabled:
        raise UserFacingError("VIP Tests are disabled on this server.")
    if not draft.game_name or not draft.game_link or not draft.looking_for or not draft.requirements:
        raise UserFacingError("Game name, link, looking-for, and requirements are required.")
    if not is_valid_url(draft.game_link):
        raise UserFacingError("Game link must be a valid http(s) URL.")
    if not draft.platforms:
        raise UserFacingError("Select at least one supported platform.")
    if draft.instant is None or not draft.start_unix or not draft.end_unix or not draft.duration_minutes:
        raise UserFacingError("A start time, end time, and duration are required.")
    if draft.paid_like():
        require_paid_window(
            datetime.fromtimestamp(draft.start_unix, tz=timezone.utc),
            datetime.fromtimestamp(draft.end_unix, tz=timezone.utc),
        )
        breakdown_for(bot, draft)
    else:
        if draft.per_tester_payment or draft.mod_list:
            raise UserFacingError("Volunteer Tests must always remain free.")


def attach_instant_start(draft: RequestDraft, tz_name: str) -> None:
    start = datetime.now(timezone.utc)
    draft.timezone = draft.timezone or tz_name
    draft.start_unix = to_unix(start)
    draft.instant = True
    if draft.duration_minutes:
        end, mins = compute_end(start, duration_minutes=draft.duration_minutes)
        draft.end_unix = to_unix(end)
        draft.duration_minutes = mins


class WizardView(discord.ui.View):
    def __init__(self, bot: RoTestBot, draft: RequestDraft):
        super().__init__(timeout=bot.cfg.wizard_timeout_seconds)
        self.bot = bot
        self.draft = draft
        self.rebuild()

    async def on_timeout(self) -> None:
        self.bot.drafts.pop(self.draft.user_id, None)
        self.stop()

    def rebuild(self) -> "WizardView":
        self.clear_items()
        step = self.draft.step
        builders = {
            "type": self._type,
            "testers": self._testers,
            "payment": self._payment_btn,
            "confirm_payment": self._continue,
            "game": self._game_btn,
            "platforms": self._platforms,
            "schedule_type": self._schedule,
            "timezone": self._timezone_region,
            "start": self._start_btn,
            "duration": self._duration,
            "confirm_duration": self._confirm_duration,
            "mod_list": self._mod_list,
            "summary": self._summary,
        }
        builders.get(step, self._continue)()
        if step != "type":
            from rotest.ui import _emoji

            self.add_item(_BackButton(_emoji(self.bot, "back")))
        return self

    def _type(self) -> None:
        options = [
            discord.SelectOption(label="Volunteer Test (Free)", value="volunteer", description="Always free. No paid add-ons."),
            discord.SelectOption(label="Paid Test", value="paid", description="5–20 testers, Robux payment, scheduling, optional services."),
        ]
        if self.bot.cfg.vip_test.enabled:
            options.append(
                discord.SelectOption(label="VIP Test", value="vip", description="3–10 testers, 750+ Robux each, 1000 Robux VIP fee, free Instant.",
                                     emoji=_vip_emoji(self.bot))
            )
        self.add_item(_TypeSelect(options))

    def _testers(self) -> None:
        prices = _cfg_prices(self.bot, self.draft)
        options = [
            discord.SelectOption(label=str(n), value=str(n))
            for n in range(prices.min_testers, prices.max_testers + 1)
        ]
        self.add_item(_TesterSelect(options))

    def _payment_btn(self) -> None:
        prices = _cfg_prices(self.bot, self.draft)
        choices = reward_choices(self.bot.cfg.reward_options, prices.min_payment)
        if choices:
            self.add_item(_RewardSelect([discord.SelectOption(label=f"{c} Robux", value=str(c)) for c in choices]))
        self.add_item(_OpenModalButton("Custom amount", "payment"))

    def _game_btn(self) -> None:
        self.add_item(_OpenModalButton("Enter game details", "game"))

    def _platforms(self) -> None:
        self.add_item(_PlatformSelect())

    def _schedule(self) -> None:
        self.add_item(_ChoiceButton("Instant Testing", "instant", discord.ButtonStyle.primary))
        self.add_item(_ChoiceButton("Scheduled Testing", "scheduled", discord.ButtonStyle.secondary))

    def _timezone_region(self) -> None:
        options = [discord.SelectOption(label=region, value=region) for region in TZ_REGIONS]
        self.add_item(_RegionSelect(options))
        self.add_item(_OpenModalButton("Enter an IANA time zone", "custom_tz"))

    def _start_btn(self) -> None:
        self.add_item(_OpenModalButton("Enter start date and time", "start"))
        self.add_item(_ChoiceButton("Use a different input time zone", "pick_tz", discord.ButtonStyle.secondary))

    def _duration(self) -> None:
        options = []
        for mins in DURATION_CHOICES:
            hours, rem = divmod(mins, 60)
            label = f"{hours}h {rem}m" if hours and rem else (f"{hours} hour" if hours == 1 else (f"{hours} hours" if hours else f"{mins} minutes"))
            options.append(discord.SelectOption(label=label, value=str(mins)))
        self.add_item(_DurationSelect(options))
        self.add_item(_OpenModalButton("Custom duration or end time", "custom_duration"))

    def _confirm_duration(self) -> None:
        self.add_item(_ChoiceButton("Confirm duration", "duration_ok", discord.ButtonStyle.success))

    def _mod_list(self) -> None:
        self.add_item(_ChoiceButton("Yes, add Moderator List (+fee)", "mod_yes", discord.ButtonStyle.primary))
        self.add_item(_ChoiceButton("No", "mod_no", discord.ButtonStyle.secondary))

    def _continue(self) -> None:
        self.add_item(_ChoiceButton("Continue", "continue", discord.ButtonStyle.success))

    def _summary(self) -> None:
        self.add_item(_ChoiceButton("Confirm and create ticket", "submit", discord.ButtonStyle.success))
        options = [
            discord.SelectOption(label="Edit test type", value="type"),
            discord.SelectOption(label="Edit game details", value="game"),
            discord.SelectOption(label="Edit platforms", value="platforms"),
            discord.SelectOption(label="Edit schedule type", value="schedule_type"),
            discord.SelectOption(label="Edit duration", value="duration"),
        ]
        if self.draft.paid_like():
            options.insert(1, discord.SelectOption(label="Edit testers / payment", value="testers"))
            if "mod_list" in planned_steps(self.bot, self.draft):
                options.append(discord.SelectOption(label="Edit moderator list option", value="mod_list"))
        if self.draft.instant is False:
            options.append(discord.SelectOption(label="Edit time zone", value="timezone"))
            options.append(discord.SelectOption(label="Edit start time", value="start"))
        self.add_item(_EditSelect(options))


async def render(interaction: discord.Interaction, bot: RoTestBot, draft: RequestDraft, *, first: bool = False) -> None:
    view = WizardView(bot, draft)
    embed = step_embed(bot, draft)
    if first:
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        return
    if interaction.response.is_done():
        await interaction.edit_original_response(embed=embed, view=view)
    else:
        await interaction.response.edit_message(embed=embed, view=view)


def _draft_from(interaction: discord.Interaction) -> tuple["RoTestBot", RequestDraft]:
    bot: RoTestBot = interaction.client  # type: ignore[assignment]
    draft = bot.drafts.get(interaction.user.id)
    if not draft:
        raise UserFacingError("This request wizard has expired. Run `/test-request` again.")
    return bot, draft


def apply_reward(bot: RoTestBot, draft: RequestDraft, amount: int) -> None:
    """Validate a per-tester reward against this type's minimum/tester bounds, then store it."""
    calculate_total(int(draft.tester_count or 0), amount, cfg=_cfg_prices(bot, draft), test_type=draft.test_type or "paid")
    draft.per_tester_payment = amount


class _RewardSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Reward per tester", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        try:
            apply_reward(bot, draft, int(self.values[0]))
        except PricingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        advance(bot, draft)
        await render(interaction, bot, draft)


def _vip_emoji(bot: RoTestBot) -> discord.PartialEmoji | None:
    from rotest.ui import _emoji

    return _emoji(bot, "vip")


class _BackButton(discord.ui.Button):
    def __init__(self, emoji: discord.PartialEmoji | None = None) -> None:
        super().__init__(style=discord.ButtonStyle.secondary, label="Back", row=4, emoji=emoji)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        try:
            bot, draft = _draft_from(interaction)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        go_back(bot, draft)
        await render(interaction, bot, draft)


class _TypeSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Select a test type", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        draft.test_type = self.values[0]
        if draft.test_type == "volunteer":
            draft.per_tester_payment = 0
            draft.mod_list = False
            draft.tester_count = None
        advance(bot, draft)
        await render(interaction, bot, draft)


class _TesterSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Number of testers", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        draft.tester_count = int(self.values[0])
        advance(bot, draft)
        await render(interaction, bot, draft)


class _PlatformSelect(discord.ui.Select):
    def __init__(self) -> None:
        options = [discord.SelectOption(label=p, value=p) for p in PLATFORM_OPTIONS]
        super().__init__(placeholder="Supported platforms", options=options, min_values=1, max_values=len(options))

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        draft.platforms = list(self.values)
        advance(bot, draft)
        await render(interaction, bot, draft)


class _RegionSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Select your region", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        zones = TZ_REGIONS[self.values[0]]
        view: WizardView = self.view  # type: ignore[assignment]
        view.clear_items()
        view.add_item(_ZoneSelect(zones))
        view.add_item(_OpenModalButton("Enter an IANA time zone", "custom_tz"))
        from rotest.ui import _emoji

        view.add_item(_BackButton(_emoji(bot, "back")))
        embed = step_embed(bot, draft)
        embed.add_field(name="Region", value=self.values[0], inline=False)
        await interaction.response.edit_message(embed=embed, view=view)


class _ZoneSelect(discord.ui.Select):
    def __init__(self, zones: list[str]) -> None:
        options = [discord.SelectOption(label=z, value=z) for z in zones]
        super().__init__(placeholder="Select your time zone", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        zone = self.values[0]
        draft.timezone = zone
        draft.step = "start"
        await render(interaction, bot, draft)


class _DurationSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Select a duration", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        try:
            _apply_duration(draft, int(self.values[0]))
        except ScheduleError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        advance(bot, draft)
        await render(interaction, bot, draft)


class _EditSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Edit a section", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        draft.return_to_summary = True
        go_to(bot, draft, self.values[0])
        await render(interaction, bot, draft)


class _ChoiceButton(discord.ui.Button):
    def __init__(self, label: str, action: str, style: discord.ButtonStyle) -> None:
        super().__init__(style=style, label=label)
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        from rotest.tickets import submit_draft

        try:
            bot, draft = _draft_from(interaction)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        action = self.action
        try:
            if action == "instant":
                draft.instant = True
                attach_instant_start(draft, draft.timezone or bot.cfg.default_timezone)
            elif action == "scheduled":
                draft.instant = False
                draft.start_unix = None
                draft.end_unix = None
                draft.timezone = draft.timezone or bot.cfg.default_timezone
            elif action == "pick_tz":
                go_to(bot, draft, "timezone")
                await render(interaction, bot, draft)
                return
            elif action == "duration_ok":
                if not draft.start_unix or not draft.end_unix:
                    raise UserFacingError("Set a duration first.")
            elif action == "mod_yes":
                draft.mod_list = True
            elif action == "mod_no":
                draft.mod_list = False
            elif action == "continue":
                pass
            elif action == "submit":
                validate_draft(bot, draft)
                await interaction.response.defer(ephemeral=True)
                message = await submit_draft(bot, interaction, draft)
                bot.drafts.pop(draft.user_id, None)
                await interaction.edit_original_response(content=message, embed=None, view=None)
                return
            advance(bot, draft)
            await render(interaction, bot, draft)
        except (UserFacingError, PricingError, ScheduleError) as exc:
            if interaction.response.is_done():
                await interaction.followup.send(str(exc), ephemeral=True)
            else:
                await interaction.response.send_message(str(exc), ephemeral=True)


class _OpenModalButton(discord.ui.Button):
    def __init__(self, label: str, kind: str) -> None:
        super().__init__(style=discord.ButtonStyle.primary, label=label)
        self.kind = kind

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        try:
            bot, draft = _draft_from(interaction)
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        kind = self.kind
        if kind == "payment":
            await interaction.response.send_modal(PaymentModal(bot, draft))
        elif kind == "game":
            await interaction.response.send_modal(GameModal(bot, draft))
        elif kind == "start":
            await interaction.response.send_modal(StartModal(bot, draft))
        elif kind == "custom_duration":
            await interaction.response.send_modal(DurationModal(bot, draft))
        elif kind == "custom_tz":
            await interaction.response.send_modal(TimezoneModal(bot, draft))


def _apply_duration(draft: RequestDraft, minutes: int) -> None:
    if not draft.start_unix:
        raise ScheduleError("Set a start time before choosing a duration.")
    start = datetime.fromtimestamp(draft.start_unix, tz=timezone.utc)
    end, mins = compute_end(start, duration_minutes=minutes)
    draft.end_unix = to_unix(end)
    draft.duration_minutes = mins


class PaymentModal(discord.ui.Modal, title="Tester payment"):
    amount = discord.ui.TextInput(label="Custom amount (Robux per tester)", placeholder="Paid min 100 · VIP min 750", required=True, max_length=10)

    def __init__(self, bot: RoTestBot, draft: RequestDraft) -> None:
        super().__init__()
        self.bot = bot
        self.draft = draft
        if draft.per_tester_payment:
            self.amount.default = str(draft.per_tester_payment)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            amount = int(str(self.amount.value).strip())
            calculate_total(
                int(self.draft.tester_count or 0),
                amount,
                cfg=_cfg_prices(self.bot, self.draft),
                test_type=self.draft.test_type or "paid",
            )
        except (TypeError, ValueError):
            await interaction.response.send_message("Enter a whole number of Robux.", ephemeral=True)
            return
        except PricingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        self.draft.per_tester_payment = amount
        advance(self.bot, self.draft)
        await render(interaction, self.bot, self.draft)


class GameModal(discord.ui.Modal, title="Game information"):
    game_name = discord.ui.TextInput(label="Game name", max_length=100, required=True)
    game_link = discord.ui.TextInput(label="Game link", placeholder="https://...", max_length=200, required=True)
    looking_for = discord.ui.TextInput(label="Looking for", style=discord.TextStyle.paragraph, max_length=1000, required=True)
    requirements = discord.ui.TextInput(label="Requirements", style=discord.TextStyle.paragraph, max_length=1000, required=True)

    def __init__(self, bot: RoTestBot, draft: RequestDraft) -> None:
        super().__init__()
        self.bot = bot
        self.draft = draft
        if draft.game_name:
            self.game_name.default = draft.game_name
        if draft.game_link:
            self.game_link.default = draft.game_link
        if draft.looking_for:
            self.looking_for.default = draft.looking_for
        if draft.requirements:
            self.requirements.default = draft.requirements

    async def on_submit(self, interaction: discord.Interaction) -> None:
        link = str(self.game_link.value).strip()
        if not is_valid_url(link):
            await interaction.response.send_message("Game link must be a valid http(s) URL.", ephemeral=True)
            return
        self.draft.game_name = str(self.game_name.value).strip()
        self.draft.game_link = link
        self.draft.looking_for = str(self.looking_for.value).strip()
        self.draft.requirements = str(self.requirements.value).strip()
        if not all([self.draft.game_name, self.draft.looking_for, self.draft.requirements]):
            await interaction.response.send_message("All game fields are required.", ephemeral=True)
            return
        advance(self.bot, self.draft)
        await render(interaction, self.bot, self.draft)


class StartModal(discord.ui.Modal, title="Scheduled start"):
    when = discord.ui.TextInput(label="Start time (YYYY-MM-DD HH:MM)", placeholder="2026-12-01 18:30", required=True, max_length=32)

    def __init__(self, bot: RoTestBot, draft: RequestDraft) -> None:
        super().__init__()
        self.bot = bot
        self.draft = draft

    async def on_submit(self, interaction: discord.Interaction) -> None:
        tz_name = self.draft.timezone or self.bot.cfg.default_timezone
        try:
            start = parse_local_datetime(str(self.when.value), tz_name)
            start = validate_scheduled_start(start, tz_name=tz_name)
        except ScheduleError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        self.draft.start_unix = to_unix(start)
        self.draft.timezone = tz_name
        if self.draft.duration_minutes:
            try:
                _apply_duration(self.draft, self.draft.duration_minutes)
            except ScheduleError:
                self.draft.end_unix = None
        advance(self.bot, self.draft)
        await render(interaction, self.bot, self.draft)


class DurationModal(discord.ui.Modal, title="Duration or end time"):
    duration = discord.ui.TextInput(label="Duration in minutes (optional)", required=False, max_length=6)
    end_time = discord.ui.TextInput(label="End time YYYY-MM-DD HH:MM (optional)", required=False, max_length=32)

    def __init__(self, bot: RoTestBot, draft: RequestDraft) -> None:
        super().__init__()
        self.bot = bot
        self.draft = draft

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not self.draft.start_unix:
            await interaction.response.send_message("Set a start time first.", ephemeral=True)
            return
        start = datetime.fromtimestamp(self.draft.start_unix, tz=timezone.utc)
        tz_name = self.draft.timezone or self.bot.cfg.default_timezone
        dur_raw = str(self.duration.value or "").strip()
        end_raw = str(self.end_time.value or "").strip()
        try:
            if dur_raw:
                end, mins = compute_end(start, duration_minutes=int(dur_raw))
            elif end_raw:
                end_dt = parse_local_datetime(end_raw, tz_name)
                end, mins = compute_end(start, end=end_dt, tz_name=tz_name)
            else:
                raise ScheduleError("Enter a duration in minutes or an ending time.")
        except (TypeError, ValueError, ScheduleError) as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        self.draft.end_unix = to_unix(end)
        self.draft.duration_minutes = mins
        advance(self.bot, self.draft)
        await render(interaction, self.bot, self.draft)


class TimezoneModal(discord.ui.Modal, title="Custom time zone"):
    name = discord.ui.TextInput(label="IANA time zone", placeholder="Asia/Kolkata", required=True, max_length=64)

    def __init__(self, bot: RoTestBot, draft: RequestDraft) -> None:
        super().__init__()
        self.bot = bot
        self.draft = draft

    async def on_submit(self, interaction: discord.Interaction) -> None:
        zone = str(self.name.value).strip()
        if not is_valid_tz(zone):
            await interaction.response.send_message(
                f"`{zone}` is not a valid IANA time zone. Example: `Asia/Kolkata`.",
                ephemeral=True,
            )
            return
        self.draft.timezone = zone
        self.draft.step = "start"
        await render(interaction, self.bot, self.draft)
