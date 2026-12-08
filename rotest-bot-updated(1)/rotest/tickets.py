"""Test-request and deposit tickets: private thread/channel, staff Accept/Decline, close, logs.

What existed before this tightening: submitting a request created a hidden text channel
named ticket-{id} under `channels.tickets_category`, visible to the host and Staff, with
no buttons. Staff used `/test-approve` and `/test-decline`. Deposits were recorded with
`/deposit-confirm` after staff pasted a gamepass link in that same test ticket. There was
no deposit ticket, no close button, no per-user open-ticket cap, and logs went only to
`channels.logs`.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import aiosqlite
import discord

from rotest.listings import log_action, refresh_test_messages
from rotest.util import UserFacingError, is_staff, test_embed, type_label
from rotest.wizard import RequestDraft, breakdown_for, validate_draft

if TYPE_CHECKING:
    from rotest.bot import RoTestBot

log = logging.getLogger(__name__)

KIND_REQUEST = "request"
KIND_DEPOSIT = "deposit"
OPEN = "open"
ACCEPTED, DECLINED, CLOSED = "accepted", "declined", "closed"
KINDS = {KIND_REQUEST, KIND_DEPOSIT}


class TicketError(UserFacingError):
    """User-facing ticket error."""


# ---------- pure rules (no Discord, easy to test) ----------

def assert_kind(kind: str) -> str:
    if kind not in KINDS:
        raise TicketError(f"Unknown ticket type: {kind}")
    return kind


def can_open(existing: dict[str, Any] | None, kind: str) -> None:
    if existing and existing.get("status") == OPEN:
        raise TicketError(
            f"You already have an open {kind} ticket (`{existing['ticket_id']}`). "
            "Close it before opening another."
        )


def can_review(is_staff_member: bool, ticket: dict[str, Any]) -> None:
    if not is_staff_member:
        raise TicketError("Only staff can accept or decline test requests.")
    if ticket["kind"] != KIND_REQUEST:
        raise TicketError("Only request tickets can be accepted or declined.")
    if ticket["status"] != OPEN:
        raise TicketError(f"This ticket is already {ticket['status']}.")


def can_close(actor_id: int, ticket: dict[str, Any], is_staff_member: bool) -> None:
    if ticket["status"] == CLOSED:
        raise TicketError("This ticket is already closed.")
    if not is_staff_member and int(actor_id) != int(ticket["user_id"]):
        raise TicketError("Only staff or the ticket opener can close this ticket.")


# ---------- persistence ----------

async def open_ticket_row(db: Any, kind: str, user_id: int, test_id: str | None = None) -> dict[str, Any]:
    kind = assert_kind(kind)
    can_open(await db.open_ticket_for(user_id, kind), kind)
    ticket_id = await db.next_id("tickets", "TK")
    try:
        return await db.create_ticket(ticket_id, kind, user_id, test_id=test_id, status=OPEN)
    except aiosqlite.IntegrityError as exc:
        raise TicketError(f"You already have an open {kind} ticket. Close it before opening another.") from exc


async def set_status(db: Any, ticket_id: str, status: str) -> dict[str, Any]:
    row = await db.update_ticket(ticket_id, status=status)
    if not row:
        raise TicketError("Unknown ticket.")
    return row


async def log_ticket(bot: Any, action: str, ticket: dict[str, Any], actor_id: int, detail: str = "") -> None:
    title = f"Ticket {action} · `{ticket['ticket_id']}`"
    body = (
        f"**{ticket['kind']}** ticket for <@{ticket['user_id']}>"
        + (f" · test `{ticket['test_id']}`" if ticket.get("test_id") else "")
        + f"\nBy <@{actor_id}> · status **{ticket['status']}**"
        + (f"\n{detail}" if detail else "")
    )
    embed = discord.Embed(title=title, description=body, color=discord.Color.blurple())
    await bot.db.add_audit(f"ticket_{action}", actor_id, "ticket", ticket["ticket_id"],
                           {"kind": ticket["kind"], "status": ticket["status"], "test_id": ticket.get("test_id"),
                            "detail": detail})
    channel_id = bot.cfg.channels.request_logs or bot.cfg.channels.logs
    if not channel_id:
        return
    from rotest.listings import _get_channel

    channel = await _get_channel(bot, channel_id)
    if channel is None:
        return
    try:
        await channel.send(embed=embed)
    except (discord.Forbidden, discord.HTTPException) as exc:
        log.info("Could not write request log: %s", exc)


# ---------- Discord parent / channel ----------

def ticket_overwrites(guild: discord.Guild, host: discord.abc.User, staff_role_ids: list[int]) -> dict:
    overwrites: dict = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, manage_channels=True, manage_threads=True,
            embed_links=True, read_message_history=True, attach_files=True,
        ),
    }
    member = host if isinstance(host, discord.Member) else guild.get_member(host.id)
    if member:
        overwrites[member] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True
        )
    for role_id in staff_role_ids:
        role = guild.get_role(role_id)
        if role:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True
            )
    return overwrites


def ticket_parent(bot: Any, guild: discord.Guild) -> Any:
    """Prefer `channels.request` (thread parent or category); fall back to tickets_category."""
    for cid in (bot.cfg.channels.request, bot.cfg.channels.tickets_category):
        if cid:
            ch = guild.get_channel(cid)
            if ch is not None:
                return ch
    return None


async def create_ticket_channel(
    bot: Any, guild: discord.Guild, host: discord.abc.User, name: str, reason: str
) -> discord.abc.Messageable:
    parent = ticket_parent(bot, guild)
    if isinstance(parent, discord.CategoryChannel):
        return await guild.create_text_channel(
            name=name, category=parent, overwrites=ticket_overwrites(guild, host, bot.cfg.staff_role_ids), reason=reason
        )
    if isinstance(parent, discord.TextChannel) and reason.startswith("RoTest request"):
        return await guild.create_text_channel(
            name=name, category=parent.category, overwrites=ticket_overwrites(guild, host, bot.cfg.staff_role_ids),
            reason=reason,
        )
    if parent is not None and hasattr(parent, "create_thread"):
        thread = await parent.create_thread(  # type: ignore[union-attr]
            name=name, type=discord.ChannelType.private_thread, invitable=False, reason=reason
        )
        try:
            await thread.add_user(host)  # type: ignore[union-attr]
        except (discord.HTTPException, AttributeError):
            pass
        return thread
    # Last resort: a hidden guild channel, as the original tickets did.
    return await guild.create_text_channel(
        name=name, overwrites=ticket_overwrites(guild, host, bot.cfg.staff_role_ids), reason=reason
    )


# ---------- staff review + close (used by buttons and slash commands) ----------

async def accept_ticket(bot: Any, ticket: dict[str, Any], staff_id: int, is_staff_member: bool) -> dict[str, Any]:
    can_review(is_staff_member, ticket)
    from rotest.review import approve_pending_test

    if not ticket.get("test_id"):
        raise TicketError("This request ticket has no test attached.")
    await approve_pending_test(bot, ticket["test_id"], staff_id)
    ticket = await set_status(bot.db, ticket["ticket_id"], ACCEPTED)
    await log_ticket(bot, "accepted", ticket, staff_id)
    return ticket


async def decline_ticket(
    bot: Any, ticket: dict[str, Any], staff_id: int, is_staff_member: bool, reason: str | None = None
) -> dict[str, Any]:
    can_review(is_staff_member, ticket)
    from rotest.review import decline_pending_test

    if ticket.get("test_id"):
        await decline_pending_test(bot, ticket["test_id"], staff_id, reason)
    ticket = await set_status(bot.db, ticket["ticket_id"], DECLINED)
    await log_ticket(bot, "declined", ticket, staff_id, reason or "")
    return ticket


async def close_ticket(bot: Any, ticket: dict[str, Any], actor_id: int, is_staff_member: bool) -> dict[str, Any]:
    test = await bot.db.get_test(ticket["test_id"]) if ticket["kind"] == "report" else None
    can_close(actor_id, ticket, is_staff_member or bool(test and test["host_id"] == actor_id))
    if test and ticket.get("channel_id"):
        channel = bot.get_channel(ticket["channel_id"]) or await bot.fetch_channel(ticket["channel_id"])
        reporter = channel.guild.get_member(ticket["user_id"])
        if reporter:
            rule = channel.overwrites_for(reporter)
            rule.send_messages = False
            await channel.set_permissions(reporter, overwrite=rule)
    ticket = await set_status(bot.db, ticket["ticket_id"], CLOSED)
    await log_ticket(bot, "closed", ticket, actor_id)
    return ticket


async def on_request_reviewed(bot: Any, channel_id: int, status: str, staff_id: int, reason: str | None = None) -> None:
    """Keep the ticket row in sync when staff use /test-approve or /test-decline."""
    ticket = await bot.db.get_ticket_by_channel(int(channel_id))
    if not ticket or ticket["status"] != OPEN:
        return
    ticket = await set_status(bot.db, ticket["ticket_id"], status)
    await log_ticket(bot, status, ticket, staff_id, reason or "")


# ---------- views (persistent, timeout=None) ----------

class TicketView(discord.ui.View):
    def __init__(self, bot: Any, ticket_id: str, kind: str):
        super().__init__(timeout=None)
        self.bot, self.ticket_id, self.kind = bot, ticket_id, kind
        if kind == KIND_REQUEST:
            self.add_item(_TicketButton("Accept", f"rotest:tk:accept:{ticket_id}", discord.ButtonStyle.success, "accept"))
            self.add_item(_TicketButton("Decline", f"rotest:tk:decline:{ticket_id}", discord.ButtonStyle.danger, "decline"))
        self.add_item(_TicketButton("Close ticket", f"rotest:tk:close:{ticket_id}", discord.ButtonStyle.secondary, "close"))


class _TicketButton(discord.ui.Button):
    def __init__(self, label: str, custom_id: str, style: discord.ButtonStyle, action: str):
        super().__init__(style=style, label=label, custom_id=custom_id)
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:  # type: ignore[override]
        view: TicketView = self.view  # type: ignore[assignment]
        ticket = await view.bot.db.get_ticket(view.ticket_id)
        if not ticket:
            await interaction.response.send_message("Unknown ticket.", ephemeral=True)
            return
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        staff = is_staff(member, view.bot.cfg.staff_role_ids)
        try:
            if self.action == "accept":
                await accept_ticket(view.bot, ticket, interaction.user.id, staff)
                msg = "Request accepted. The test will be announced if funding is in place."
            elif self.action == "decline":
                await decline_ticket(view.bot, ticket, interaction.user.id, staff)
                msg = "Request declined."
            else:
                await close_ticket(view.bot, ticket, interaction.user.id, staff)
                msg = "Ticket closed."
        except (TicketError, UserFacingError) as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(msg, ephemeral=True)


def register_ticket_views(bot: Any, rows: list[dict[str, Any]]) -> list[str]:
    ids = []
    for row in rows:
        bot.add_view(TicketView(bot, row["ticket_id"], row["kind"]))
        ids.append(row["ticket_id"])
    return ids


# ---------- open helpers used by submit / slash / checkout ----------

async def spawn_ticket(
    bot: Any, guild: discord.Guild, host: discord.abc.User, kind: str,
    *, test_id: str | None = None, content: str, embed: discord.Embed | None = None, extra: dict | None = None,
) -> dict[str, Any]:
    ticket = await open_ticket_row(bot.db, kind, host.id, test_id)
    name = f"ticket-{(test_id or ticket['ticket_id']).lower()}"
    try:
        channel = await create_ticket_channel(bot, guild, host, name, reason=f"RoTest {kind} ticket {ticket['ticket_id']}")
    except discord.Forbidden as exc:
        await set_status(bot.db, ticket["ticket_id"], CLOSED)
        raise TicketError(
            "I could not create a ticket. Grant the bot **Manage Channels** / **Manage Threads** "
            "and set `channels.request`."
        ) from exc
    view = TicketView(bot, ticket["ticket_id"], kind)
    bot.add_view(view)
    msg = await channel.send(content=content, embed=embed, view=view, **(extra or {}))  # type: ignore[arg-type]
    ticket = await bot.db.update_ticket(ticket["ticket_id"], channel_id=channel.id, message_id=msg.id) or ticket
    await log_ticket(bot, "opened", ticket, host.id)
    return ticket


async def open_deposit_ticket(bot: Any, interaction: discord.Interaction) -> str:
    if interaction.guild is None:
        raise TicketError("Open a deposit ticket in the server.")
    ticket = await spawn_ticket(
        bot, interaction.guild, interaction.user, KIND_DEPOSIT,
        content=(
            f"Deposit ticket for {interaction.user.mention}.\n"
            "Staff: send the group-fund gamepass link here, then run `/deposit-confirm`. "
            "The opener or staff can press **Close ticket** when done."
        ),
    )
    mention = getattr(bot.get_channel(ticket["channel_id"]), "mention", f"`{ticket['channel_id']}`")
    return f"Opened deposit ticket `{ticket['ticket_id']}` in {mention}."


# ---------- test-request submit (creates the request ticket) ----------

async def submit_draft(bot: Any, interaction: discord.Interaction, draft: RequestDraft) -> str:
    validate_draft(bot, draft)
    if interaction.guild is None:
        raise TicketError("Open the request in the testing server.")
    can_open(await bot.db.open_ticket_for(draft.user_id, KIND_REQUEST), KIND_REQUEST)
    br = breakdown_for(bot, draft)
    test_id = await bot.db.next_id("tests", "RT")
    instant_now = bool(draft.instant)
    status = "pending"
    await bot.db.upsert_user(draft.user_id, draft.username)
    test = await bot.db.create_test(
        {
            "test_id": test_id, "test_type": draft.test_type, "status": status, "host_id": draft.user_id,
            "game_name": draft.game_name, "game_link": draft.game_link, "looking_for": draft.looking_for,
            "requirements": draft.requirements or "", "platforms": draft.platforms, "tester_count": draft.tester_count,
            "per_tester_payment": br.per_tester_payment, "instant": br.instant_fee > 0 or instant_now,
            "mod_list": br.mod_list_fee > 0, "instant_fee": br.instant_fee, "mod_list_fee": br.mod_list_fee,
            "tester_subtotal": br.tester_subtotal, "total_payment": br.total, "type_fee": br.type_fee,
            "start_unix": draft.start_unix, "end_unix": draft.end_unix, "duration_minutes": draft.duration_minutes,
            "timezone": draft.timezone,
        }
    )
    participants = await bot.db.list_participants(test_id)
    embed = test_embed(test, participants, kind="ticket")
    from rotest.ops import balance

    embed.add_field(name="Developer balance", value=f"{await balance(bot.db, draft.user_id):,} Robux")
    staff_roles = [role for role_id in bot.cfg.staff_role_ids if (role := interaction.guild.get_role(role_id))]
    pings = " ".join(role.mention for role in staff_roles)
    extra: dict[str, Any] = {"allowed_mentions": discord.AllowedMentions(roles=staff_roles, users=False, everyone=False)}
    if test["test_type"] in {"vip", "private"} or test.get("instant"):
        from rotest.features import banner_file

        file, url = banner_file("vip" if test["test_type"] in {"vip", "private"} else "instant")
        embed.set_image(url=url)
        extra["file"] = file
    try:
        ticket = await spawn_ticket(
            bot, interaction.guild, interaction.user, KIND_REQUEST, test_id=test_id,
            content=f"{pings}\nNew {type_label(test['test_type']).lower()} request from <@{draft.user_id}>.".strip(),
            embed=embed, extra=extra,
        )
    except TicketError as exc:
        await bot.db.update_test(test_id, status="cancelled")
        return str(exc)
    await bot.db.update_test(test_id, ticket_channel_id=ticket.get("channel_id"))
    if bot.cfg.auto_approve:
        from rotest.review import approve_pending_test

        try:
            test = await approve_pending_test(bot, test_id, draft.user_id)
            status = test["status"]
        except UserFacingError as exc:
            await log_ticket(bot, "awaiting-funds", ticket, draft.user_id, str(exc))
        else:
            await set_status(bot.db, ticket["ticket_id"], ACCEPTED)
    await bot.db.add_audit("test_created", draft.user_id, "test", test_id, {"status": status, "type": draft.test_type})
    await log_action(
        bot,
        embed=discord.Embed(
            title=f"Test created · {test_id}",
            description=f"{type_label(draft.test_type or '')} by <@{draft.user_id}> — status **{status}**.",
            color=discord.Color.blue(),
        ),
    )
    extra_txt = " Staff: use **Accept** / **Decline** here, or `/test-approve` / `/test-decline`." if status == "pending" else ""
    mention = f"<#{ticket['channel_id']}>" if ticket.get("channel_id") else "the ticket"
    return (
        f"Created ticket for **{test['game_name']}** (`{test_id}`) in {mention}.{extra_txt}\n"
        "You can follow the request in your ticket."
    )
