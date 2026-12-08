"""Panels replicating vd_gaming99's collage: Paid Services, Instant/Scheduled Test,
Scheduled Close, request form, and funding-wallet checkout. Emoji IDs come from config."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import discord

from rotest.util import UserFacingError, is_valid_url

if TYPE_CHECKING:
    from rotest.bot import RoTestBot

PANEL_COLOR = discord.Color.from_rgb(245, 166, 35)  # orange/yellow bar
SERVICES = (
    ("reward_list", "We’ll Choose Who to Reward for You", "Staff review reports and list the testers who met your requirements."),
)
CLOSE_OPTIONS = (("1h", 60), ("2h", 120), ("6h", 360), ("12h", 720), ("24h", 1440), ("48h", 2880))
PLATFORMS = (("Mobile", "mobile"), ("Console", "console"), ("PC", "pc"))


def _emoji(bot: RoTestBot, key: str) -> discord.PartialEmoji | None:
    raw = bot.cfg.emoji(key)
    if not raw:
        return None
    try:
        return discord.PartialEmoji.from_str(raw)
    except Exception:
        return None


def _robux(bot: RoTestBot) -> str:
    return bot.cfg.emoji("robux", "R$")


# ---------- Paid Services ----------

def services_embed(bot: RoTestBot) -> discord.Embed:
    e = discord.Embed(title="Paid Services", color=PANEL_COLOR)
    for key, name, desc in SERVICES:
        e.add_field(name=f"{bot.cfg.emoji(key)} {name}".strip(), value=desc, inline=False)
    return e


class PaidServicesView(discord.ui.View):
    def __init__(self, bot: RoTestBot):
        super().__init__(timeout=None)
        for row, (key, name, _) in enumerate(SERVICES):
            self.add_item(_ServiceButton(bot, key, name, row))
            url = bot.cfg.sample_urls.get(key, "")
            if is_valid_url(url):
                self.add_item(discord.ui.Button(label="View Sample", url=url, row=row))
            else:
                self.add_item(_NoticeButton(f"rotest:svc:sample:{key}", "View Sample", "Sample coming soon.", row))


class _ServiceButton(discord.ui.Button):
    def __init__(self, bot: RoTestBot, key: str, name: str, row: int):
        price = int(bot.cfg.services.get(key, 0))
        super().__init__(style=discord.ButtonStyle.danger, label=str(price), emoji=_emoji(bot, "robux"),
                         custom_id=f"rotest:svc:buy:{key}", row=row)
        self.name_, self.price = name, price

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        await interaction.response.send_message(
            f"**{self.name_}** costs **{self.price} Robux**. Mention it in your test ticket; staff will send "
            "the group-fund gamepass link and record your deposit.", ephemeral=True)


class _NoticeButton(discord.ui.Button):
    def __init__(self, custom_id: str, label: str, notice: str, row: int | None = None,
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary,
                 emoji: discord.PartialEmoji | None = None):
        super().__init__(style=style, label=label, custom_id=custom_id, row=row, emoji=emoji)
        self.notice = notice

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        await interaction.response.send_message(self.notice, ephemeral=True)


# ---------- Instant / Scheduled Test ----------

def instant_embed(bot: RoTestBot) -> discord.Embed:
    price = int(bot.cfg.services.get("instant_test", 0))
    return discord.Embed(title=f"{bot.cfg.emoji('instant')} Instant Test ({price})".strip(), color=PANEL_COLOR,
                         description="Start testing as soon as staff accept your request.")


class InstantTestView(discord.ui.View):
    def __init__(self, bot: RoTestBot):
        super().__init__(timeout=None)
        self.bot = bot
        self.select.emoji = _emoji(bot, "instant")

    @discord.ui.button(label="Select", style=discord.ButtonStyle.primary, custom_id="rotest:instant:select")
    async def select(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        from rotest.cogs.requests import start_request

        await start_request(interaction, self.bot)


def scheduled_embed(bot: RoTestBot) -> discord.Embed:
    e = discord.Embed(title=f"{bot.cfg.emoji('scheduled')} Scheduled Test".strip(), color=PANEL_COLOR)
    e.description = f"{bot.cfg.emoji('calendar')} Pick a test type and book a start time.".strip()
    return e


class ScheduledTestView(discord.ui.View):
    def __init__(self, bot: RoTestBot):
        super().__init__(timeout=None)
        self.bot = bot
        self.add_item(_RequestButton(_emoji(bot, "calendar")))


def request_panel_embed(bot: RoTestBot) -> discord.Embed:
    from rotest.wizard import RequestDraft, step_embed

    return step_embed(bot, RequestDraft(user_id=0, username=""))


class RequestPanelView(discord.ui.View):
    def __init__(self, bot: RoTestBot) -> None:
        super().__init__(timeout=None)
        self.add_item(_RequestButton())


class _RequestButton(discord.ui.Button):
    def __init__(self, emoji: discord.PartialEmoji | None = None) -> None:
        super().__init__(label="Request a Test", style=discord.ButtonStyle.success,
                         custom_id="rotest:request:new", emoji=emoji)

    async def callback(self, interaction: discord.Interaction) -> None:
        from rotest.cogs.requests import start_request

        await start_request(interaction, interaction.client)


class _SlotButton(discord.ui.Button):
    def __init__(self, idx: int, slot: str, row: int, emoji: discord.PartialEmoji | None = None):
        super().__init__(style=discord.ButtonStyle.secondary, label=f"Select: {slot}"[:80],
                         custom_id=f"rotest:slot:{idx}", row=row, emoji=emoji)
        self.slot = slot

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot: RoTestBot = interaction.client  # type: ignore[assignment]
        await bot.db.set_kv(f"slot:{interaction.user.id}", self.slot)
        await interaction.response.send_message(f"Selected **{self.slot}**. Press **Confirm**.", ephemeral=True)


class _ConfirmSlot(discord.ui.Button):
    def __init__(self, row: int, emoji: discord.PartialEmoji | None = None):
        super().__init__(style=discord.ButtonStyle.success, label="Confirm", custom_id="rotest:slot:confirm", row=row, emoji=emoji)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot: RoTestBot = interaction.client  # type: ignore[assignment]
        slot = await bot.db.get_kv(f"slot:{interaction.user.id}")
        if not slot:
            await interaction.response.send_message("Select a slot first.", ephemeral=True)
            return
        await bot.db.add_audit("slot_confirmed", interaction.user.id, "slot", slot, None)
        await start_form(interaction, bot, instant=False, slot=slot)


def close_embed(bot: RoTestBot) -> discord.Embed:
    return discord.Embed(title=f"{bot.cfg.emoji('clock')} Scheduled Close".strip(), color=PANEL_COLOR,
                         description="When do you want your test to end?")


class ScheduledCloseView(discord.ui.View):
    def __init__(self, bot: RoTestBot):
        super().__init__(timeout=None)
        self.add_item(_CloseSelect(_emoji(bot, "clock")))


class _CloseSelect(discord.ui.Select):
    def __init__(self, emoji: discord.PartialEmoji | None = None) -> None:
        super().__init__(placeholder="When do you want your test to end?", custom_id="rotest:close:select",
                         options=[discord.SelectOption(label=f"{l} after start", value=str(m), emoji=emoji)
                                  for l, m in CLOSE_OPTIONS])

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        bot: RoTestBot = interaction.client  # type: ignore[assignment]
        await bot.db.set_kv(f"close:{interaction.user.id}", self.values[0])
        await interaction.response.send_message(f"Test will close {int(self.values[0]) // 60}h after start.", ephemeral=True)


# ---------- Request form ----------

@dataclass
class FormState:
    user_id: int
    instant: bool = True
    slot: str | None = None
    looking_for: str = ""
    reward_amount: int = 0
    reward_cap: str = ""
    reward_requirements: str = ""
    tester_limit: int = 0
    request_type: str = "paid"
    platforms: set[str] = field(default_factory=set)
    group_access: bool = False


def form_embed(bot: RoTestBot, st: FormState) -> discord.Embed:
    e = discord.Embed(title="Test Request", color=PANEL_COLOR)
    plat = " ".join(f"{bot.cfg.emoji(k)} {n}".strip() for n, k in PLATFORMS if n in st.platforms) or "—"
    for name, value in (
        ("Looking For", st.looking_for or "—"),
        ("Reward Amount", f"{st.reward_amount} {_robux(bot)}" if st.reward_amount else "—"),
        ("Reward Cap", st.reward_cap or "—"),
        ("Reward Requirements", st.reward_requirements or "—"),
        ("Tester Limit", str(st.tester_limit or "—")),
        ("Type of Request", st.request_type.title()),
        ("Supported Platforms", plat),
        ("Group Access", "On" if st.group_access else "Off"),
    ):
        e.add_field(name=name, value=value, inline=name not in {"Looking For", "Reward Requirements"})
    if st.slot:
        e.set_footer(text=f"Scheduled slot: {st.slot}")
    return e


async def start_form(interaction: discord.Interaction, bot: RoTestBot, *, instant: bool, slot: str | None = None) -> None:
    forms = bot.__dict__.setdefault("forms", {})
    st = FormState(user_id=interaction.user.id, instant=instant, slot=slot)
    forms[interaction.user.id] = st
    await interaction.response.send_message(embed=form_embed(bot, st), view=RequestFormView(bot, st), ephemeral=True)


class RequestFormView(discord.ui.View):
    def __init__(self, bot: RoTestBot, st: FormState):
        super().__init__(timeout=bot.cfg.wizard_timeout_seconds)
        self.bot, self.st = bot, st
        self.add_item(_TypeSelect(st, _emoji(bot, "vip")))
        for name, key in PLATFORMS:
            self.add_item(_PlatformToggle(bot, name, key, name in st.platforms))
        self.add_item(_GroupToggle(st.group_access, _emoji(bot, "group")))
        self.add_item(_NoticeButton("rotest:form:support", "Support", "Ask staff in your ticket or the support channel.", 3,
                                    emoji=_emoji(bot, "support")))
        self.add_item(_FormBack(_emoji(bot, "back")))
        self.add_item(_FormNext(_emoji(bot, "next")))

    async def rerender(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(embed=form_embed(self.bot, self.st), view=RequestFormView(self.bot, self.st))


class _TypeSelect(discord.ui.Select):
    def __init__(self, st: FormState, vip_emoji: discord.PartialEmoji | None = None):
        opts = [discord.SelectOption(label=l, value=v, default=st.request_type == v, emoji=vip_emoji if v == "vip" else None)
                for l, v in (("Paid", "paid"), ("VIP", "vip"), ("Volunteer", "volunteer"))]
        super().__init__(placeholder="Type of Request", options=opts, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        view: RequestFormView = self.view  # type: ignore[assignment]
        view.st.request_type = self.values[0]
        await view.rerender(interaction)


class _PlatformToggle(discord.ui.Button):
    def __init__(self, bot: RoTestBot, name: str, key: str, on: bool):
        super().__init__(label=name, emoji=_emoji(bot, key), row=1,
                         style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary)
        self.pname = name

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        view: RequestFormView = self.view  # type: ignore[assignment]
        view.st.platforms ^= {self.pname}
        await view.rerender(interaction)


class _GroupToggle(discord.ui.Button):
    def __init__(self, on: bool, emoji: discord.PartialEmoji | None = None):
        super().__init__(label=f"Group Access: {'On' if on else 'Off'}", row=2, emoji=emoji,
                         style=discord.ButtonStyle.success if on else discord.ButtonStyle.danger)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        view: RequestFormView = self.view  # type: ignore[assignment]
        view.st.group_access = not view.st.group_access
        await view.rerender(interaction)


class _FormBack(discord.ui.Button):
    def __init__(self, emoji: discord.PartialEmoji | None = None) -> None:
        super().__init__(label="Back", style=discord.ButtonStyle.secondary, row=3, emoji=emoji)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        await interaction.response.edit_message(content="Request form closed.", embed=None, view=None)


class _FormNext(discord.ui.Button):
    def __init__(self, emoji: discord.PartialEmoji | None = None) -> None:
        super().__init__(label="Next", style=discord.ButtonStyle.primary, row=3, emoji=emoji)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        view: RequestFormView = self.view  # type: ignore[assignment]
        if not view.st.looking_for:
            await interaction.response.send_modal(FormModal(view.bot, view.st))
        else:
            await interaction.response.send_modal(GameModal(view.bot, view.st))


def parse_form(st: FormState, *, looking_for: str, reward_amount: str, reward_cap: str,
               reward_requirements: str, tester_limit: str) -> FormState:
    try:
        amount = int(reward_amount.strip() or 0)
        limit = int(tester_limit.strip())
    except ValueError as exc:
        raise UserFacingError("Reward Amount and Tester Limit must be whole numbers.") from exc
    if limit <= 0 or amount < 0:
        raise UserFacingError("Tester Limit must be positive and Reward Amount non-negative.")
    st.looking_for, st.reward_amount, st.reward_cap = looking_for.strip(), amount, reward_cap.strip()
    st.reward_requirements, st.tester_limit = reward_requirements.strip(), limit
    return st


class FormModal(discord.ui.Modal, title="Test Request"):
    looking_for = discord.ui.TextInput(label="Looking For", style=discord.TextStyle.paragraph, max_length=500)
    reward_amount = discord.ui.TextInput(label="Reward Amount (Robux per tester)", max_length=7)
    reward_cap = discord.ui.TextInput(label="Reward Cap", required=False, max_length=100)
    reward_requirements = discord.ui.TextInput(label="Reward Requirements", style=discord.TextStyle.paragraph, max_length=500)
    tester_limit = discord.ui.TextInput(label="Tester Limit", max_length=3)

    def __init__(self, bot: RoTestBot, st: FormState):
        super().__init__()
        self.bot, self.st = bot, st

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            parse_form(self.st, looking_for=str(self.looking_for), reward_amount=str(self.reward_amount),
                       reward_cap=str(self.reward_cap), reward_requirements=str(self.reward_requirements),
                       tester_limit=str(self.tester_limit))
        except UserFacingError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.edit_message(embed=form_embed(self.bot, self.st), view=RequestFormView(self.bot, self.st))


class GameModal(discord.ui.Modal, title="Game"):
    game_name = discord.ui.TextInput(label="Game name", max_length=100)
    game_link = discord.ui.TextInput(label="Game link (https://...)", max_length=300)

    def __init__(self, bot: RoTestBot, st: FormState):
        super().__init__()
        self.bot, self.st = bot, st

    async def on_submit(self, interaction: discord.Interaction) -> None:
        from rotest.wizard import RequestDraft, render

        st = self.st
        if not st.platforms:
            await interaction.response.send_message("Pick at least one platform first.", ephemeral=True)
            return
        reqs = st.reward_requirements + (f"\nReward cap: {st.reward_cap}" if st.reward_cap else "")
        reqs += f"\nGroup access: {'On' if st.group_access else 'Off'}" + (f"\nRequested slot: {st.slot}" if st.slot else "")
        draft = RequestDraft(
            user_id=interaction.user.id, username=interaction.user.display_name, test_type=st.request_type,
            game_name=str(self.game_name).strip(), game_link=str(self.game_link).strip(),
            looking_for=st.looking_for, requirements=reqs.strip(),
            platforms=[p for p, _ in PLATFORMS if p in st.platforms],
            tester_count=st.tester_limit if st.request_type != "volunteer" else None,
            per_tester_payment=st.reward_amount if st.request_type != "volunteer" else None,
            instant=st.instant, timezone=self.bot.cfg.default_timezone, step="schedule_type",
        )
        self.bot.drafts[interaction.user.id] = draft
        await render(interaction, self.bot, draft)


# ---------- Funding wallet checkout ----------

@dataclass(frozen=True)
class Checkout:
    reward: int
    fees: int
    total: int
    balance: int
    deposit: int


def checkout_totals(test: dict[str, Any], balance: int, hosting_fee: int = 0) -> Checkout:
    """Dev pays reward budget + chosen services; no hosting fee. Deposit = shortfall."""
    reward = int(test.get("tester_subtotal") or 0)
    fees = int(test.get("total_payment") or 0) - reward + int(hosting_fee)
    total = reward + fees
    already = int(test.get("charged") or 0)
    need = max(0, total - already)
    return Checkout(reward=reward, fees=fees, total=total, balance=balance, deposit=max(0, need - balance))


def checkout_embed(bot: RoTestBot, test: dict[str, Any], co: Checkout) -> discord.Embed:
    r = _robux(bot)
    e = discord.Embed(title=f"{bot.cfg.emoji('wallet')} Funding Wallet · {test['test_id']}".strip(), color=PANEL_COLOR)
    e.add_field(name="Reward", value=f"{co.reward} {r}", inline=True)
    e.add_field(name="Fees", value=f"{co.fees} {r}", inline=True)
    e.add_field(name="Deposit", value=f"{co.deposit} {r}", inline=True)
    e.add_field(name="Wallet balance", value=f"{co.balance} {r}", inline=False)
    e.set_footer(text="Pay via the group-fund gamepass staff send in your ticket. Balance is reusable, not withdrawable.")
    return e


class _OpenDepositButton(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(label="Open Deposit Ticket", style=discord.ButtonStyle.primary, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        from rotest import tickets
        bot = interaction.client
        try:
            msg = await tickets.open_deposit_ticket(bot, interaction)
            await interaction.response.send_message(msg, ephemeral=True)
        except tickets.TicketError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)


class CheckoutView(discord.ui.View):
    def __init__(self, bot: RoTestBot, test_id: str):
        super().__init__(timeout=None)
        self.bot, self.test_id = bot, test_id
        if is_valid_url(bot.cfg.deposit_url):
            self.add_item(discord.ui.Button(label="Deposit Funds", url=bot.cfg.deposit_url, row=0, emoji=_emoji(bot, "wallet")))
        else:
            self.add_item(_NoticeButton(f"rotest:co:dep:{test_id}", "Deposit Funds",
                                        "Staff will post the gamepass link in your ticket.", 0, emoji=_emoji(bot, "wallet")))
        self.submit.emoji = _emoji(bot, "confirm")
        self.add_item(_OpenDepositButton())

    @discord.ui.button(label="Refresh", style=discord.ButtonStyle.secondary, row=0)
    async def refresh(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        from rotest import ops

        test = await self.bot.db.get_test(self.test_id)
        if not test:
            await interaction.response.send_message("Unknown test.", ephemeral=True)
            return
        co = checkout_totals(test, await ops.balance(self.bot.db, int(test["host_id"])), self.bot.cfg.fees.dev_hosting_fee)
        await interaction.response.edit_message(embed=checkout_embed(self.bot, test, co), view=self)

    @discord.ui.button(label="Submit", style=discord.ButtonStyle.success, row=0)
    async def submit(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self.bot.db.add_audit("checkout_submitted", interaction.user.id, "test", self.test_id, None)
        await interaction.response.send_message(
            f"Submitted. Staff: verify the gamepass purchase, run `/deposit-confirm`, then `/test-approve {self.test_id}`.")
