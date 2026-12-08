"""DB-backed wallet, payout, blacklist, volunteer, and leaderboard rules (temp SQLite, restart-safe)."""

import asyncio
import tempfile
from pathlib import Path

import pytest

from rotest import ops
from rotest.db import Database
from rotest.economy import DAY, EconomyError

NOW = 1_800_000_000


def run(coro):
    async def guarded():
        try:
            await coro
        finally:
            for db in list(OPEN):
                await db.close()
            OPEN.clear()
    return asyncio.run(guarded())


OPEN: list = []
_orig_connect = Database.connect


async def _tracked_connect(self):
    OPEN.append(self)
    await _orig_connect(self)

Database.connect = _tracked_connect  # close leaked aiosqlite threads if an assert fails


async def _test(db, tid, ttype="paid", host=100, testers=5, per=100, extra=0, status="pending"):
    return await db.create_test({
        "test_id": tid, "test_type": ttype, "status": status, "host_id": host, "game_name": "G",
        "game_link": "https://x.y", "looking_for": "l", "requirements": "r", "platforms": ["PC"],
        "tester_count": testers if ttype != "volunteer" else None,
        "per_tester_payment": per if ttype != "volunteer" else 0,
        "tester_subtotal": testers * per if ttype != "volunteer" else 0,
        "total_payment": testers * per + extra if ttype != "volunteer" else 0,
        "instant_fee": extra, "mod_list_fee": 0, "type_fee": 0,
    })


def test_balance_charge_refund_carry_over_and_persistence():
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            db = Database(path); await db.connect()
            test = await _test(db, "RT-1", testers=5, per=100, extra=200)  # 700 total
            with pytest.raises(EconomyError, match="Insufficient"):
                await ops.charge_for_test(db, test)
            assert await ops.confirm_deposit(db, 100, 1000, staff_id=9) == 1000
            assert await ops.charge_for_test(db, test) == 700
            test = await db.get_test("RT-1")
            assert await ops.charge_for_test(db, test) == 700  # idempotent
            assert await ops.balance(db, 100) == 300
            assert await ops.refund_unused(db, test, completed=3) == 200  # 2 unused slots
            await db.close()
            db = Database(path); await db.connect()  # restart
            assert await ops.balance(db, 100) == 500  # leftover reusable on next test
            nxt = await _test(db, "RT-2", testers=5, per=100)
            assert await ops.charge_for_test(db, nxt) == 500
            assert await ops.balance(db, 100) == 0
            assert await ops.refund_cancelled(db, await db.get_test("RT-2")) == 500
            assert await ops.balance(db, 100) == 500
            with pytest.raises(EconomyError):
                await ops.confirm_deposit(db, 100, 0, staff_id=9)
            await db.close()
    run(go())


def test_full_payout_rewards_store_net_and_fee():
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db"); await db.connect()
            await _test(db, "RT-1")
            row = await db.create_reward_row("RW-1", "RT-1", 7, 90, gross=100, fee=10)
            assert (row["amount"], row["pending"], row["gross"], row["fee"]) == (90, 90, 100, 10)
            await db.close()
    run(go())


def test_blacklist_expiry_volunteer_reduction_and_restart():
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            db = Database(path); await db.connect()
            exp = await ops.add_blacklist(db, 5, given_by=1, now=NOW, days=30)
            assert exp == NOW + 30 * DAY and await ops.is_blacklisted(db, 5, NOW)
            assert await ops.volunteer_reduce(db, 5) == exp - DAY
            assert await ops.volunteer_reduce(db, 6) is None
            await db.close()
            db = Database(path); await db.connect()  # restart: expiry survives
            assert (await db.get_blacklist(5))["expires_unix"] == exp - DAY
            assert await ops.expire_blacklists(db, exp - DAY - 1) == []
            assert await ops.expire_blacklists(db, exp - DAY) == [5]
            assert not await ops.is_blacklisted(db, 5, exp)
            await db.close()
    run(go())


def test_blacklisted_join_rules():
    from types import SimpleNamespace as NS
    from rotest.config import BotConfig
    from rotest.participation import join_test
    from rotest.util import UserFacingError

    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db"); await db.connect()
            bot = NS(db=db, cfg=BotConfig())
            await _test(db, "RT-P", status="active")
            await _test(db, "RT-V", ttype="volunteer", status="active")
            await ops.add_blacklist(db, 5, given_by=1, now=NOW + 10**6, days=30)
            user = NS(id=5, display_name="u")
            with pytest.raises(UserFacingError, match="Blacklisted"):
                await join_test(bot, user, "RT-P")
            assert "joined" in await join_test(bot, user, "RT-V")
            await db.update_test("RT-V", locked=1)
            with pytest.raises(UserFacingError, match="locked"):
                await join_test(bot, NS(id=6, display_name="v"), "RT-V")
            await db.close()
    run(go())


def test_volunteer_bug_cap_and_persistent_24h_lock():
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            db = Database(path); await db.connect()
            test = await _test(db, "RT-V", ttype="volunteer", status="active")
            await db.update_test("RT-V", lock_unix=NOW + 24 * 3600)
            test = await db.get_test("RT-V")
            assert await ops.record_bug(db, test, 7, 2, NOW) == (2, 2)
            assert await ops.record_bug(db, test, 7, 4, NOW) == (3, 1)
            assert await ops.record_bug(db, test, 7, 1, NOW) == (3, 0)
            assert await ops.lock_due(db, NOW) == []
            await db.close()
            db = Database(path); await db.connect()  # restart
            assert await ops.lock_due(db, NOW + 24 * 3600) == ["RT-V"]
            test = await db.get_test("RT-V")
            assert test["locked"] == 1
            with pytest.raises(EconomyError, match="locked"):
                await ops.record_bug(db, test, 8, 1, NOW + 24 * 3600)
            assert await ops.lock_due(db, NOW + 10**6) == []
            await db.close()
    run(go())


def test_leaderboards_order():
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db"); await db.connect()
            await _test(db, "RT-1", host=100)
            await _test(db, "RT-2", host=200)
            await db.create_reward_row("RW-1", "RT-1", 1, 450, gross=500, fee=50)
            await db.create_reward_row("RW-2", "RT-2", 2, 80, gross=100, fee=20)
            await db.create_reward_row("RW-3", "RT-2", 1, 90, gross=100, fee=10)
            for tid, uid in (("RT-1", 1), ("RT-2", 1), ("RT-2", 2)):
                await db.add_completion(tid, uid)
            assert await ops.leaderboard(db, "earned") == [(1, 540), (2, 80)]
            assert await ops.leaderboard(db, "tested") == [(1, 2), (2, 1)]
            assert await ops.leaderboard(db, "paid_out") == [(100, 500), (200, 200)]
            streak = await ops.leaderboard(db, "streak")
            assert streak[0][1] >= 1 and {u for u, _ in streak} == {1, 2}
            await db.close()
    run(go())
