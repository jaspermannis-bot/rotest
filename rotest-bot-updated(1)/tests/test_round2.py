"""Instant fee 500, résumé, DM notifications (mocked Discord), persistent reminder schedules."""

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import discord

from rotest import notify, ops
from rotest import resume as R
from rotest.cogs.economy import EconomyCog
from rotest.config import BotConfig, load_config
from rotest.db import Database
from rotest.pricing import calculate_total

NOW = 1_800_000_000


class FakeUser:
    def __init__(self, uid, closed=False):
        self.id, self.closed, self.sent = uid, closed, []

    async def send(self, text):
        if self.closed:
            raise discord.Forbidden(NS(status=403, reason="Forbidden"), "Cannot send messages to this user")
        self.sent.append(text)


class FakeBot:
    def __init__(self, db, closed=()):
        self.db, self.cfg, self.users = db, BotConfig(), {}
        self.closed = set(closed)

    def get_user(self, uid):
        return self.users.setdefault(uid, FakeUser(uid, uid in self.closed))

    async def fetch_user(self, uid):
        return self.get_user(uid)

    def get_guild(self, _):
        return None


def with_db(fn):
    def wrapper():
        async def go():
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "t.db"
                db = Database(path); await db.connect()
                try:
                    await fn(db, path)
                finally:
                    await db.close()
        asyncio.run(go())
    wrapper.__name__ = fn.__name__
    return wrapper


async def mk(db, tid, ttype="paid", host=100, start=None, status="completed", game="Obby"):
    return await db.create_test({
        "test_id": tid, "test_type": ttype, "status": status, "host_id": host, "game_name": game,
        "game_link": "https://x.y", "looking_for": "l", "requirements": "r", "platforms": ["PC"],
        "tester_count": 5, "per_tester_payment": 100 if ttype != "volunteer" else 0, "instant_fee": 0,
        "mod_list_fee": 0, "type_fee": 0, "tester_subtotal": 0, "total_payment": 0, "start_unix": start})


def test_instant_fee_is_500_everywhere():
    cfg = load_config(include_local=False)
    assert cfg.prices.instant_fee == 500 and cfg.private_test.instant_fee == 0
    assert cfg.services["instant_test"] == 500 == BotConfig().services["instant_test"]
    assert calculate_total(5, 100, instant=True).total == 1000


@with_db
async def test_resume_counts_and_markdown(db, _):
    await db.upsert_user(100, "DevDan")
    await mk(db, "RT-1", "paid", game="Tower | Defense")
    await mk(db, "RT-2", "volunteer", host=200, game="Obby")
    await mk(db, "RT-3", "private", game="Horror")
    for t in ("RT-1", "RT-2", "RT-3"):
        await db.add_completion(t, 7)
    await db.create_reward_row("RW-1", "RT-1", 7, 90, gross=100, fee=10)
    await db.create_reward_row("RW-3", "RT-3", 7, 80, gross=100, fee=20)
    rows = await db.resume_rows(7)
    s = R.summarize(rows)
    assert (s["total"], s["paid"], s["voluntary"], s["earned"]) == (3, 2, 1, 170)
    assert R.summary_line("Ann", s) == "Ann · RoTest — Attributed tests: 3 · Paid: 2 · Voluntary: 1"
    embed, files = await R.build(NS(db=db, cfg=BotConfig()), NS(id=7, display_name="Ann", mention="<@7>"))
    file = files[0]
    assert embed.title == "Tester Résumé" and "Attributed tests: 3" in embed.description
    md = file.fp.read().decode()
    assert file.filename.endswith(".md") and "# Tester Résumé — Ann" in md
    assert "| Tower / Defense | DevDan | Paid |" in md and "| Obby | 200 | Volunteer |" in md and "| 90 |" in md


@with_db
async def test_each_dm_trigger_and_closed_dms(db, _):
    bot = FakeBot(db, closed={13})
    assert await notify.send_dm(bot, 1, "paid", amount=90, test_id="RT-1", game="Obby", fee=10)
    assert "90 Robux" in bot.users[1].sent[0] and "Fee: 10" in bot.users[1].sent[0]
    assert await notify.send_dm(bot, 2, "blacklisted", reason="spam", expires=notify.ts(NOW))
    assert "spam" in bot.users[2].sent[0] and f"<t:{NOW}:F>" in bot.users[2].sent[0]
    assert await notify.send_dm(bot, 3, "unblacklisted", how="expired")
    assert await notify.send_dm(bot, 4, "request_accepted", test_id="RT-9", game="G")
    assert await notify.send_dm(bot, 4, "request_declined", test_id="RT-9", game="G", reason=None)
    assert "declined" in bot.users[4].sent[1] and "Reason: —" in bot.users[4].sent[1]
    bot.cfg.dm_templates["paid"] = "Got {amount} for {test_id} {unknown}"
    assert await notify.send_dm(bot, 5, "paid", amount=5, test_id="RT-2")
    assert bot.users[5].sent == ["Got 5 for RT-2 {unknown}"]
    # closed DMs: no exception, returns False, audited
    assert await notify.send_dm(bot, 13, "paid", amount=1, test_id="x", game="g", fee=0) is False
    async with db.db.execute("SELECT COUNT(*) FROM audit_logs WHERE action = 'dm_failed'") as cur:
        assert (await cur.fetchone())[0] == 1


@with_db
async def test_active_tester_reminders_persist_and_never_duplicate(db, path):
    bot = FakeBot(db)
    bot.cfg.active_reminder_count, bot.cfg.active_reminder_interval_days = 2, 7
    assert await notify.active_tester_awarded(bot, 9, now=NOW)
    assert "Active Tester" in bot.users[9].sent[0]
    await notify.active_tester_awarded(bot, 9, now=NOW + 5)  # re-award: no new rows
    await db.close()
    db2 = Database(path); await db2.connect()  # restart
    bot.db = db2
    try:
        assert await notify.flush_due(bot, NOW + 6 * 86400) == 0
        assert await notify.flush_due(bot, NOW + 7 * 86400) == 1
        assert await notify.flush_due(bot, NOW + 7 * 86400) == 0
        assert await notify.flush_due(bot, NOW + 30 * 86400) == 1
        assert sum("Reminder" in t for t in bot.users[9].sent) == 2
    finally:
        await db2.close()
    await db.connect()


@with_db
async def test_starting_soon_lead_time_persistence_no_duplicates_and_closed(db, path):
    bot = FakeBot(db, closed={22})
    start = NOW + 3600
    await mk(db, "RT-S", "paid", start=start, status="upcoming")
    for uid in (21, 22):
        await db.add_participant("RT-S", uid)
    assert await notify.queue_starting_soon(bot, NOW) == 0  # 60 min out, lead is 30
    assert await notify.queue_starting_soon(bot, start - 1800) == 2
    assert await notify.queue_starting_soon(bot, start - 1700) == 0
    await db.close()
    await db.connect()  # restart
    assert await notify.flush_due(bot, start - 1700) == 1  # 22 has DMs closed
    assert await notify.queue_starting_soon(bot, start - 60) == 0
    assert await notify.flush_due(bot, start - 60) == 0
    assert len(bot.users[21].sent) == 1 and "RT-S" in bot.users[21].sent[0]


@with_db
async def test_scheduler_expiry_dm_and_welcome_stub(db, _):
    bot = FakeBot(db)
    cog = EconomyCog(bot)
    await ops.add_blacklist(db, 31, given_by=1, now=NOW, days=30)
    expired, _ = await cog.run_due(NOW + 30 * 86400)
    assert expired == [31] and "expired" in bot.users[31].sent[0]
    assert await cog.welcome(40) is False and 40 not in bot.users  # disabled by default
    bot.cfg.welcome_enabled = True
    bot.cfg.welcome_channels = {"verify_channel": "123", "support_channel": "#help"}
    assert await cog.welcome(40)
    text = bot.users[40].sent[0]
    assert "Welcome to RoTest" in text and "Bloxlink" in text and "<#123>" in text and "#help" in text
    assert "10%" in text and "20%" in text
