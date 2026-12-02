"""Channel routing, ticket open/dup/permissions/accept-decline/deposit/close + logs, restart."""

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from rotest.config import BotConfig, load_config
from rotest.db import Database
from rotest.listings import announcement_channel_id, listing_channel_id
from rotest import ops, tickets
from rotest.tickets import (
    ACCEPTED, CLOSED, DECLINED, KIND_DEPOSIT, KIND_REQUEST, OPEN, TicketError,
    accept_ticket, can_close, can_open, can_review, close_ticket, decline_ticket,
    log_ticket, open_ticket_row, register_ticket_views, set_status,
)
from rotest.util import UserFacingError

VOL, PAID, VIP = 1565637249327173703, 1565637337294184459, 1577362888979386468
UPCOMING, BOARD, REQ, LOGS = 1565636991264235540, 1565636905649832046, 1565290765901627484, 1577363538908020877


class FakeChannel:
    def __init__(self, cid):
        self.id, self.sent, self.mention = cid, [], f"<#{cid}>"

    async def send(self, content=None, embed=None, view=None, **kw):
        self.sent.append({"content": content, "embed": embed, "view": view})
        return NS(id=9000 + len(self.sent))


class FakeBot:
    def __init__(self, db, cfg=None):
        self.db, self.cfg = db, cfg or BotConfig()
        self.cfg.channels.request_logs = self.cfg.channels.logs = LOGS
        self.channels = {LOGS: FakeChannel(LOGS)}
        self.views, self.guilds = [], []
        self.users = {}

    def get_channel(self, cid):
        return self.channels.get(cid)

    def get_user(self, uid):
        bot = self
        class U:
            async def send(self, *a, **k):
                bot.users.setdefault(uid, []).append((a, k))
        return U()

    async def fetch_user(self, uid):
        return self.get_user(uid)

    def add_view(self, view, *a, **k):
        self.views.append(view)

    def get_guild(self, _=None):
        return None


async def actions(db):
    async with db.db.execute("SELECT action FROM audit_logs") as cur:
        return {str(r[0]) for r in await cur.fetchall()}


def run(fn):
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            db = Database(path)
            await db.connect()
            try:
                await fn(db, path)
            finally:
                await db.close()
    asyncio.run(go())


async def mk(db, tid="RT-1", ttype="paid", host=100, status="pending", per=100, cap=5, instant=0, start=None):
    return await db.create_test({
        "test_id": tid, "test_type": ttype, "status": status, "host_id": host, "game_name": "Game",
        "game_link": "https://x.y", "looking_for": "l", "requirements": "r", "platforms": ["PC"],
        "tester_count": cap, "per_tester_payment": per, "instant": instant, "instant_fee": 0,
        "mod_list_fee": 0, "type_fee": 0, "tester_subtotal": cap * per, "total_payment": cap * per,
        "start_unix": start,
    })


def test_channel_ids_and_routing():
    cfg = load_config(include_local=False)
    ch = cfg.channels
    assert (ch.volunteer, ch.paid, ch.vip, ch.upcoming, ch.board) == (VOL, PAID, VIP, UPCOMING, BOARD)
    assert (ch.request, ch.request_logs, ch.logs, ch.spotlight, ch.active) == (REQ, LOGS, LOGS, 1577369800856838245, 0)
    bot = NS(cfg=cfg)
    assert announcement_channel_id(bot, {"test_type": "volunteer"}) == VOL
    assert announcement_channel_id(bot, {"test_type": "paid"}) == PAID
    assert announcement_channel_id(bot, {"test_type": "vip"}) == VIP
    for ttype in ("volunteer", "paid", "vip"):
        assert listing_channel_id(bot, {"test_type": ttype, "status": "upcoming"}) == UPCOMING
    # Active tests live on the board; no per-test listing when active is unset / equals board
    assert listing_channel_id(bot, {"test_type": "paid", "status": "active"}) is None
    cfg.channels.active = 99
    assert listing_channel_id(bot, {"test_type": "paid", "status": "active"}) == 99
    cfg.channels.active = BOARD
    assert listing_channel_id(bot, {"test_type": "paid", "status": "active"}) is None


def test_ticket_permissions_and_dup_rules():
    can_open(None, "request")
    with pytest.raises(TicketError, match="already have an open request"):
        can_open({"status": "open", "ticket_id": "TK-1"}, "request")
    can_open({"status": "closed", "ticket_id": "TK-1"}, "request")  # a closed one does not block
    ticket = {"kind": "request", "status": "open", "user_id": 5, "ticket_id": "TK-1"}
    can_review(True, ticket)
    with pytest.raises(TicketError, match="Only staff"):
        can_review(False, ticket)
    with pytest.raises(TicketError, match="Only request tickets"):
        can_review(True, {**ticket, "kind": "deposit"})
    with pytest.raises(TicketError, match="already accepted"):
        can_review(True, {**ticket, "status": "accepted"})
    can_close(5, ticket, False)
    can_close(9, ticket, True)
    with pytest.raises(TicketError, match="staff or the ticket opener"):
        can_close(8, ticket, False)
    with pytest.raises(TicketError, match="already closed"):
        can_close(5, {**ticket, "status": "closed"}, True)


def test_ticket_open_dup_accept_decline_deposit_close_logs_and_restart():
    async def body(db, path):
        bot = FakeBot(db)
        await mk(db, "RT-1", host=100)
        await ops.confirm_deposit(db, 100, 2000, staff_id=1)

        t = await open_ticket_row(db, KIND_REQUEST, 100, "RT-1")
        assert t["status"] == OPEN and t["kind"] == KIND_REQUEST
        with pytest.raises(TicketError, match="already have an open request"):
            await open_ticket_row(db, KIND_REQUEST, 100, "RT-2")
        # a deposit ticket for the same user is a different type — allowed
        dep = await open_ticket_row(db, KIND_DEPOSIT, 100)
        assert dep["ticket_id"] != t["ticket_id"]

        # non-staff cannot accept / decline / close someone else's ticket
        with pytest.raises(TicketError, match="Only staff"):
            await accept_ticket(bot, t, staff_id=2, is_staff_member=False)
        with pytest.raises(TicketError, match="Only staff"):
            await decline_ticket(bot, t, 2, False)
        with pytest.raises(TicketError, match="staff or the ticket opener"):
            await close_ticket(bot, t, 2, False)

        t = await accept_ticket(bot, t, staff_id=9, is_staff_member=True)
        assert t["status"] == ACCEPTED
        assert (await db.get_test("RT-1"))["status"] in {"upcoming", "active"}
        assert "ticket_accepted" in await actions(db)
        with pytest.raises(TicketError, match="already accepted"):
            await accept_ticket(bot, t, 9, True)

        # opener can close an accepted ticket; logs persist
        t = await close_ticket(bot, t, 100, False)
        assert t["status"] == CLOSED
        assert "ticket_closed" in await actions(db)

        # decline path on a fresh request
        await mk(db, "RT-2", host=200, ttype="volunteer", per=0, cap=0)
        t2 = await open_ticket_row(db, KIND_REQUEST, 200, "RT-2")
        t2 = await decline_ticket(bot, t2, 9, True, "not a fit")
        assert t2["status"] == DECLINED
        assert (await db.get_test("RT-2"))["status"] == "cancelled"
        assert "ticket_declined" in await actions(db)
        async with db.db.execute("SELECT details FROM audit_logs WHERE action = 'ticket_declined'") as cur:
            assert "not a fit" in (await cur.fetchone())[0]

        # deposit-confirm logs against the deposit ticket
        dep = await db.update_ticket(dep["ticket_id"], channel_id=55) or dep
        bot.channels[55] = FakeChannel(55)
        await tickets.log_ticket(bot, "deposit-confirmed", dep, 9, "Deposit of **500** confirmed")
        assert "ticket_deposit-confirmed" in await actions(db)

        # restart: open deposit ticket still listed, views re-registered, no second open
        await db.close()
        db2 = Database(path); await db2.connect()
        try:
            bot.db = db2
            open_rows = await db2.list_open_tickets()
            assert [r["ticket_id"] for r in open_rows] == [dep["ticket_id"]]
            bot.views.clear()
            ids = register_ticket_views(bot, open_rows)
            assert ids == [dep["ticket_id"]] and bot.views and bot.views[0].timeout is None
            with pytest.raises(TicketError, match="already have an open deposit"):
                await open_ticket_row(db2, KIND_DEPOSIT, 100)
            # closed request does not block a new request
            await open_ticket_row(db2, KIND_REQUEST, 100, "RT-3")
        finally:
            await db2.close()
        await db.connect()
    run(body)
