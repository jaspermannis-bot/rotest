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
    slot_page: int = 0
    step: str = "type"
    return_to_summary: bool = False
    history: list[str] = field(default_factory=list)
    view: discord.ui.View | None = field(default=None, repr=False)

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
        steps.append("payment")
    steps += ["game", "platforms", "details", "schedule_type"]
    if draft.instant is False:
        steps += ["start"]
    if draft.paid_like():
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
    title = type_label(draft.test_type) if draft.test_type else "Request a Test"
    color = discord.Color.gold()
    desc = {
        "type": "**🎯 Volunteer Test**\nFree community testing.\n\n**🤑 Paid Test**\nReward testers with Robux.\n\n**👑 VIP Test**\nExperienced testers will look for issues in your game.",
        "payment": "Choose the reward per tester and how many testers you want to reward.",
        "game": "Tell testers what to look for in your game.",
        "platforms": "Choose the platforms your game supports.",
        "details": "Check the game details before picking a time.",
        "schedule_type": "Start when staff approve your request, or pick a time in the next two days.",
        "timezone": (
            "Optional: choose a time zone only for the times you type in this booking. "
            "The default is IST (`Asia/Kolkata`). Viewers never pick a zone — every "
            "posted time uses Discord timestamps (`<t:unix:F>` / `<t:unix:R>`) and shows "
            "in each viewer's own local time."
        ),
        "start": "Pick a start time. Slots are 30 minutes apart.",
        "duration": "Choose how long the test should run, or enter a custom duration / end time.",
        "confirm_duration": "Please confirm the start, end, and duration.",
        "mod_list": "We’ll choose who to reward for you. Staff review the reports and make a list of testers who met your requirements.",
        "summary": "Check your request and total before opening a ticket.",
    }.get(draft.step, "Continue the request.")
    if draft.step == "type" and not bot.cfg.vip_test.enabled:
        desc = desc.split("\n\n**👑", 1)[0]
    embed = discord.Embed(title=title, description=desc, color=color)
    if draft.step == "payment":
        embed.title = "Tester Rewards"
        amount, count = draft.per_tester_payment, draft.tester_count
        embed.add_field(name="Reward amount", value=f"{amount:,} Robux" if amount else "Choose an amount")
        embed.add_field(name="Tester limit", value=str(count) if count else "Choose a limit")
        if amount and count:
            embed.add_field(name="Tester subtotal", value=f"{amount * count:,} Robux")
    if draft.step == "timezone":
        embed.add_field(name="Input time zone for this booking", value=draft.timezone or "Asia/Kolkata", inline=False)
    if draft.step == "start" and draft.timezone:
        embed.set_footer(text=f"Times shown in {draft.timezone}")
    if draft.step == "confirm_duration" and draft.start_unix and draft.end_unix:
        embed.add_field(name="Start", value=discord_timestamp(draft.start_unix, "F"), inline=False)
        embed.add_field(name="End", value=discord_timestamp(draft.end_unix, "F"), inline=False)
        hours, minutes = divmod(int(draft.duration_minutes or 0), 60)
        embed.add_field(name="Duration", value=f"{hours}h {minutes}m" if hours else f"{minutes}m", inline=True)
    if draft.step == "mod_list":
        fee = _cfg_prices(bot, draft).mod_list_fee
        embed.title = "Paid Services"
        embed.add_field(name="Reward list", value=f"{fee:,} Robux", inline=False)
    if draft.step == "details":
        embed.add_field(name="Game", value=f"{draft.game_name}\n{draft.game_link}", inline=False)
        if draft.paid_like():
            embed.add_field(name="Reward requirements", value=draft.requirements or "—", inline=False)
            embed.add_field(name="Reward", value=f"{draft.per_tester_payment:,} Robux per tester")
            embed.add_field(name="Tester limit", value=str(draft.tester_count))
        embed.add_field(name="Looking For", value=draft.looking_for or "—", inline=False)
        embed.add_field(name="Platforms", value=", ".join(draft.platforms))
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
        ("Platforms", ", ".join(draft.platforms) or "—"),
    ]
    if draft.paid_like():
        fields.insert(4, ("Reward requirements", draft.requirements or "—"))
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
                fields.append(("Reward list", f"{br.mod_list_fee} Robux"))
            if br.type_fee:
                fields.append(("VIP Test fee", f"{br.type_fee} Robux"))
            hosting = bot.cfg.fees.dev_hosting_fee
            if hosting:
                fields.append(("Hosting fee", f"{hosting:,} Robux"))
            fields.append(("Total due", f"**{br.total + hosting:,} Robux**"))
    else:
        fields.append(("Payment", "Free"))
    sched = "Instant Testing" if draft.instant else "Scheduled Testing"
    fields.append(("Schedule", sched))
    if draft.start_unix and draft.paid_like():
        fields.append(("Start", discord_timestamp(draft.start_unix, "F")))
    if draft.end_unix and draft.paid_like():
        fields.append(("End", discord_timestamp(draft.end_unix, "F")))
    if draft.duration_minutes and draft.paid_like():
        hours, minutes = divmod(draft.duration_minutes, 60)
        fields.append(("Duration", f"{hours}h {minutes}m" if hours else f"{minutes}m"))

    return fields


def validate_draft(bot: RoTestBot, draft: RequestDraft) -> None:
    if draft.test_type not in {"volunteer", "paid", "vip"}:
        raise UserFacingError("Choose a test type.")
    if draft.test_type == "vip" and not bot.cfg.vip_test.enabled:
        raise UserFacingError("VIP Tests are disabled on this server.")
    if not draft.game_name or not draft.game_link or not draft.looking_for or (draft.paid_like() and not draft.requirements):
        raise UserFacingError("Game name, link, looking-for, and requirements are required.")
    if not is_valid_url(draft.game_link):
        raise UserFacingError("Game link must be a valid http(s) URL.")
    if not draft.platforms:
        raise UserFacingError("Select at least one supported platform.")
    if draft.instant is None or not draft.start_unix:
        raise UserFacingError("Choose when the test should start.")
    if draft.paid_like():
        if not draft.end_unix or not draft.duration_minutes:
            raise UserFacingError("Choose how long the test should run.")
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
        if self.bot.drafts.get(self.draft.user_id) is self.draft and self.draft.view is self:
            self.bot.drafts.pop(self.draft.user_id, None)
        self.stop()

    def rebuild(self) -> "WizardView":
        self.clear_items()
        step = self.draft.step
        builders = {
            "type": self._type,
            "payment": self._payment_btn,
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
            discord.SelectOption(label="Volunteer Test (Free)", value="volunteer", description="Completely free community testing.", emoji="🎯"),
            discord.SelectOption(label="Paid Test", value="paid", description="Reward testers with Robux.", emoji="🤑"),
        ]
        if self.bot.cfg.vip_test.enabled:
            options.append(
                discord.SelectOption(label="VIP Test", value="vip", description="Experienced testers look for problems in your game.",
                                     emoji=_vip_emoji(self.bot) or "👑")
            )
        self.add_item(_TypeSelect(options))

    def _payment_btn(self) -> None:
        prices = _cfg_prices(self.bot, self.draft)
        choices = reward_choices(self.bot.cfg.reward_options, prices.min_payment)
        if choices:
            self.add_item(_RewardSelect([
                discord.SelectOption(label=f"{amount:,} Robux", value=str(amount), emoji="💰",
                                     default=amount == self.draft.per_tester_payment)
                for amount in choices
            ]))
        self.add_item(_TesterSelect([
            discord.SelectOption(label=str(count), value=str(count), emoji="👥",
                                 default=count == self.draft.tester_count)
            for count in range(prices.min_testers, prices.max_testers + 1)
        ]))
        self.add_item(_OpenModalButton("Custom amount", "payment"))
        confirm = _ChoiceButton("Continue", "payment_ok", discord.ButtonStyle.success)
        confirm.disabled = not (self.draft.per_tester_payment and self.draft.tester_count)
        self.add_item(confirm)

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
        now = now_in_tz(self.draft.timezone or self.bot.cfg.default_timezone)
        first = (now + MIN_LEAD).replace(second=0, microsecond=0)
        first = first.replace(minute=first.minute // 30 * 30) + timedelta(minutes=30)
        slots = []
        cursor = first.astimezone(timezone.utc)
        last = now.astimezone(timezone.utc) + MAX_ADVANCE
        while cursor <= last:
            slot = cursor.astimezone(now.tzinfo)
            if slot.minute in {0, 30}:
                slots.append(slot)
            cursor += timedelta(minutes=30)
        page_size = 12
        page = self.draft.slot_page % ((len(slots) + page_size - 1) // page_size)
        self.add_item(_StartSelect(slots[page * page_size:(page + 1) * page_size]))
        self.add_item(_ChoiceButton("Next", "next_slots", discord.ButtonStyle.secondary))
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
        self.add_item(_ChoiceButton("Add reward list", "mod_yes", discord.ButtonStyle.primary))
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
        ]
        if self.draft.paid_like():
            options.append(discord.SelectOption(label="Edit duration", value="duration"))
            options.insert(1, discord.SelectOption(label="Edit tester rewards", value="payment"))
            if "mod_list" in planned_steps(self.bot, self.draft):
                options.append(discord.SelectOption(label="Edit moderator list option", value="mod_list"))
        if self.draft.instant is False:
            options.append(discord.SelectOption(label="Edit time zone", value="timezone"))
            options.append(discord.SelectOption(label="Edit start time", value="start"))
        self.add_item(_EditSelect(options))


async def render(interaction: discord.Interaction, bot: RoTestBot, draft: RequestDraft, *, first: bool = False) -> None:
    if draft.view:
        draft.view.stop()
    view = draft.view = WizardView(bot, draft)
    embed = step_embed(bot, draft)
    if draft.step == "summary":
        from rotest.ops import balance

        wallet = await balance(bot.db, draft.user_id)
        embed.add_field(name="Your balance", value=f"{wallet:,} Robux", inline=True)
        if not draft.paid_like():
            embed.add_field(name="Total due", value="0 Robux", inline=True)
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
        raise UserFacingError("This request wizard has expired. Open a new request from the server panel.")
    return bot, draft


def apply_reward(bot: RoTestBot, draft: RequestDraft, amount: int) -> None:
    """Validate a per-tester reward against this type's minimum/tester bounds, then store it."""
    prices = _cfg_prices(bot, draft)
    calculate_total(draft.tester_count or prices.min_testers, amount, cfg=prices, test_type=draft.test_type or "paid")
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
        previous = draft.test_type
        draft.test_type = self.values[0]
        if previous and draft.test_type != previous and draft.return_to_summary:
            draft.return_to_summary = False
        if draft.test_type != previous and draft.paid_like():
            draft.tester_count = None
            draft.per_tester_payment = None
        if draft.test_type == "volunteer":
            draft.per_tester_payment = 0
            draft.mod_list = False
            draft.tester_count = None
            draft.requirements = None
            draft.end_unix = None
            draft.duration_minutes = None
        advance(bot, draft)
        await render(interaction, bot, draft)


class _TesterSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption]) -> None:
        super().__init__(placeholder="Number of testers", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot, draft = _draft_from(interaction)
        draft.tester_count = int(self.values[0])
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
                if draft.paid_like() and not draft.end_unix and draft.return_to_summary:
                    draft.return_to_summary = False
                    go_to(bot, draft, "duration")
                    await render(interaction, bot, draft)
                    return
            elif action == "scheduled":
                draft.instant = False
                draft.start_unix = None
                draft.end_unix = None
                draft.slot_page = 0
                draft.timezone = draft.timezone or bot.cfg.default_timezone
                if draft.return_to_summary:
                    go_to(bot, draft, "start")
                    await render(interaction, bot, draft)
                    return
            elif action == "next_slots":
                draft.slot_page += 1
                await render(interaction, bot, draft)
                return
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
            elif action == "payment_ok":
                breakdown_for(bot, draft)
            elif action == "continue":
                pass
            elif action == "submit":
                validate_draft(bot, draft)
                await interaction.response.defer(ephemeral=True)
                async with bot.test_lock(f"request:{draft.user_id}"):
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
        except (TypeError, ValueError):
            await interaction.response.send_message("Enter a whole number of Robux.", ephemeral=True)
            return
        try:
            apply_reward(self.bot, self.draft, amount)
        except PricingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await render(interaction, self.bot, self.draft)


class GameModal(discord.ui.Modal, title="Game information"):
    game_name = discord.ui.TextInput(label="Game name", max_length=100, required=True)
    game_link = discord.ui.TextInput(label="Game link", placeholder="https://...", max_length=200, required=True)
    looking_for = discord.ui.TextInput(label="Looking for", style=discord.TextStyle.paragraph, max_length=1000, required=True)
    requirements = discord.ui.TextInput(label="Reward requirements", style=discord.TextStyle.paragraph, max_length=1000, required=True)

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
        if not draft.paid_like():
            self.remove_item(self.requirements)
        elif draft.requirements:
            self.requirements.default = draft.requirements

    async def on_submit(self, interaction: discord.Interaction) -> None:
        link = str(self.game_link.value).strip()
        if not is_valid_url(link):
            await interaction.response.send_message("Game link must be a valid http(s) URL.", ephemeral=True)
            return
        self.draft.game_name = str(self.game_name.value).strip()
        self.draft.game_link = link
        self.draft.looking_for = str(self.looking_for.value).strip()
        self.draft.requirements = str(self.requirements.value).strip() if self.draft.paid_like() else None
        if not self.draft.game_name or not self.draft.looking_for or (self.draft.paid_like() and not self.draft.requirements):
            await interaction.response.send_message("All game fields are required.", ephemeral=True)
            return
        advance(self.bot, self.draft)
        await render(interaction, self.bot, self.draft)


class _StartSelect(discord.ui.Select):
    def __init__(self, slots: list[datetime]) -> None:
        super().__init__(placeholder="Choose a start time", options=[
            discord.SelectOption(label=slot.strftime("%a, %d %b at %H:%M"), value=str(to_unix(slot)))
            for slot in slots
        ])

    async def callback(self, interaction: discord.Interaction) -> None:
        bot, draft = _draft_from(interaction)
        tz_name = draft.timezone or bot.cfg.default_timezone
        start = datetime.fromtimestamp(int(self.values[0]), tz=timezone.utc)
        try:
            validate_scheduled_start(start, tz_name=tz_name)
        except ScheduleError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        draft.start_unix = to_unix(start)
        if draft.paid_like() and draft.duration_minutes:
            _apply_duration(draft, draft.duration_minutes)
        advance(bot, draft)
        await render(interaction, bot, draft)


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
