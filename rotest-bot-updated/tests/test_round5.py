"""Images, live board, monthly spotlight, achievements, /mytests numbers. No network."""

import asyncio
import io
import socket
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import discord
from PIL import Image

from rotest import features, images, ops
from rotest.config import BotConfig, load_config
from rotest.db import Database

IST = ZoneInfo("Asia/Kolkata")


def ts(*a):
    return int(datetime(*a, tzinfo=IST).timestamp())


class Msg:
    _next = 1000

    def __init__(self, embed):
        Msg._next += 1
        self.id, self.embed, self.edits = Msg._next, embed, 0

    async def edit(self, embed):
        self.embed, self.edits = embed, self.edits + 1


class Channel:
    def __init__(self):
        self.msgs, self.sent = {}, []

    async def send(self, embed=None, file=None):
        m = Msg(embed); self.msgs[m.id] = m; self.sent.append((embed, file)); return m

    async def fetch_message(self, mid):
        if mid not in self.msgs:
            raise discord.NotFound(NS(status=404, reason="nf"), "Unknown Message")
        return self.msgs[mid]


class Bot:
    def __init__(self, db, cfg=None):
        self.db, self.cfg, self.chan, self.dms = db, cfg or BotConfig(), Channel(), []
        self.cfg.channels.board = self.cfg.channels.spotlight = 77

    def get_channel(self, cid):
        return self.chan if cid == 77 else None

    def get_user(self, uid):
        bot = self
        class U:
            async def send(self, text): bot.dms.append((uid, text))
        return U()


def run(fn):
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            db = Database(path); await db.connect()
            try:
                await fn(db, path)
            finally:
                await db.close()
    asyncio.run(go())


async def mk(db, tid, ttype="paid", host=100, status="active", cap=5, per=100, start=None):
    return await db.create_test({"test_id": tid, "test_type": ttype, "status": status, "host_id": host,
        "game_name": f"Game {tid}", "game_link": "https://x.y", "looking_for": "l", "requirements": "r",
        "platforms": ["PC", "Mobile"], "tester_count": cap, "per_tester_payment": per, "instant_fee": 0,
        "mod_list_fee": 0, "type_fee": 0, "tester_subtotal": 0, "total_payment": 0, "start_unix": start})


def test_images_render_offline_and_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used")))
    for kind in ("instant", "scheduled", "vip", "payouts", "blacklist", "resume"):
        img = Image.open(io.BytesIO(images.banner(kind)))
        assert img.size == (960, 240) and img.getextrema()[0][1] > 200  # bright text drawn
    p = images.ensure_banner("vip", tmp_path)
    mtime = p.stat().st_mtime_ns
    assert images.ensure_banner("vip", tmp_path).stat().st_mtime_ns == mtime  # cached, not re-rendered
    card = Image.open(io.BytesIO(images.profile_card("Ann", {"tests": 3, "earned": 90, "streak": 2, "position": 1,
                                                             "platforms": ["PC"]}, ["First test"])))
    assert card.size == (960, 400)
    assert Image.open(io.BytesIO(images.spotlight_card("November 2026", []))).size == (960, 420)
    assert Image.open(images.ensure_badge("first_test", "First test", directory=tmp_path)).size == (128, 128)
    assert (images.FONTS / "DejaVuSans-Bold.ttf").exists() and (images.FONTS / "LICENSE-DejaVu.txt").exists()


def test_board_create_edit_recreate_idempotent():
    async def body(db, path):
        bot = Bot(db)
        await mk(db, "RT-1", start=2_000_000_000, status="upcoming")
        await mk(db, "RT-2", ttype="vip", per=750, cap=3)
        await mk(db, "RT-3", per=150)
        await db.add_participant("RT-3", 5)
        mid = await features.update_board(bot, now=1_900_000_000)
        assert len(bot.chan.sent) == 1 and await db.get_kv("board_message_id") == str(mid)
        d = bot.chan.msgs[mid].embed.description
        assert "[Game RT-3](https://x.y)" in d and "1 participant" in d and "150 Robux per tester" in d
        assert "RT-1" not in d and "RT-2" not in d
        assert await features.update_board(bot, now=1_900_000_000) == mid  # edit, not a new post
        assert len(bot.chan.sent) == 1 and bot.chan.msgs[mid].edits == 1
        await db.update_test("RT-3", status="completed")
        await features.update_board(bot)
        assert "RT-3" not in bot.chan.msgs[mid].embed.description
        del bot.chan.msgs[mid]  # someone deleted the board
        new = await features.update_board(bot)
        assert new != mid and len(bot.chan.sent) == 2 and await db.get_kv("board_message_id") == str(new)
        bot.cfg.channels.board = 0
        assert await features.update_board(bot) is None
    run(body)


def test_spotlight_once_per_month_across_restart():
    async def body(db, path):
        from rotest.features import spotlight_due, month_title

        bot = Bot(db)
        await db.upsert_user(5, "Ann")
        await mk(db, "RT-1")
        await db.add_completion("RT-1", 5)
        # 2026-11-25 11:30 IST = 2026-11-25T06:00:00Z, inside November IST
        await db.db.execute("UPDATE completions SET completed_at = ?", ("2026-11-25T06:00:00+00:00",))
        await db.create_reward_row("RW-1", "RT-1", 5, 90, gross=100, fee=10)
        await db.db.commit()
        due, label, start, end = spotlight_due(ts(2026, 12, 1, 10, 0), "Asia/Kolkata", 1, "10:00")
        assert (due, label) == (True, "2026-11") and month_title(label) == "November 2026"
        assert start.isoformat() == "2026-11-01T00:00:00+05:30" and end.isoformat() == "2026-12-01T00:00:00+05:30"
        assert not await features.maybe_post_spotlight(bot, ts(2026, 12, 1, 9, 59))  # 1st before 10:00 IST
        assert await features.maybe_post_spotlight(bot, ts(2026, 12, 1, 10, 0))
        embed, file = bot.chan.sent[0]
        assert "Top 5 Testers of the Month" in embed.title and "November 2026" in embed.title
        assert "1 tests · 90 Robux" in embed.description and file.filename == "spotlight.png"
        await db.close(); await db.connect()  # restart
        assert not await features.maybe_post_spotlight(bot, ts(2026, 12, 15, 12, 0))
        assert len(bot.chan.sent) == 1
        assert await features.maybe_post_spotlight(bot, ts(2027, 1, 1, 10, 0))  # next month posts again
        assert len(bot.chan.sent) == 2 and "December 2026" in bot.chan.sent[1][0].title
    run(body)


def test_achievements_awarded_once_and_config_driven():
    async def body(db, path):
        bot = Bot(db)
        await mk(db, "RT-V", ttype="vip", per=750, cap=3)
        await db.add_completion("RT-V", 5)
        await db.create_reward_row("RW-1", "RT-V", 5, 1200, gross=1500, fee=300)
        await db.set_bugs("RT-V", 5, 1)
        new = await features.award(bot, 5)
        assert set(new) == {"first_test", "first_bug", "first_vip", "robux_1000"}
        assert await features.award(bot, 5) == []  # dedup
        assert len([d for d in bot.dms if "achievement" in d[1]]) == 4
        assert features.labels(bot.cfg, await db.list_achievements(5))[0] in {"First test", "First bug", "First VIP test", "1000 Robux earned"}
        bot.cfg.achievements = {"custom": ("Custom one", "tests", 1)}
        bot.cfg.achievement_dm = False
        assert await features.award(bot, 5) == ["custom"] and len(bot.dms) == 4
        from rotest import resume
        md = resume.markdown("Ann", 5, [], badges=["First test"])
        assert "## Achievements" in md and "- First test" in md
    run(body)


def test_mytests_numbers():
    async def body(db, path):
        await ops.confirm_deposit(db, 100, 2000, staff_id=1)
        t1 = await mk(db, "RT-1", cap=5, per=100)
        await db.update_test("RT-1", total_payment=500)
        await ops.charge_for_test(db, await db.get_test("RT-1"))
        for u in (1, 2, 3):
            await db.add_participant("RT-1", u)
        await db.set_bugs("RT-1", 1, 2); await db.set_bugs("RT-1", 2, 1)
        await ops.refund_unused(db, await db.get_test("RT-1"), completed=3)  # 200 back
        await db.update_test("RT-1", status="completed")
        await mk(db, "RT-2", host=100, status="pending")
        await mk(db, "RT-X", host=999)
        s = await features.dev_summary(db, 100)
        assert s["balance"] == 2000 - 500 + 200
        assert (s["total_tests"], s["completed"], s["total_testers"], s["total_bugs"], s["total_spend"]) == (2, 1, 3, 3, 300)
        row = next(t for t in s["tests"] if t["test_id"] == "RT-1")
        assert (row["testers"], row["bugs"], row["spend"], row["status"]) == (3, 3, 300, "completed")
    run(body)


def test_config_channels_and_spotlight_defaults():
    cfg = load_config(include_local=False)
    assert cfg.channels.board == 1565636905649832046 and cfg.channels.spotlight == 1577369800856838245
    assert (cfg.spotlight_day, cfg.spotlight_time) == (1, "10:00")
    assert cfg.achievements == {} and set(features.achievement_defs(cfg)) >= {"first_test", "streak_7", "robux_10000"}
