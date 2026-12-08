"""DB-backed wallet / blacklist / volunteer / leaderboard operations (no Discord needed)."""

from __future__ import annotations

from typing import Any

from rotest.db import Database
from rotest.economy import (
    DAY,
    EconomyError,
    blacklist_expiry,
    check_charge,
    completion_refund,
    counted_bugs,
    is_locked,
    longest_streak,
    rank,
    reduce_blacklist,
    wallet_balance,
)


async def balance(db: Database, user_id: int) -> int:
    return wallet_balance(await db.wallet_rows(user_id))


async def confirm_deposit(db: Database, user_id: int, amount: int, staff_id: int, note: str | None = None) -> int:
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise EconomyError("Deposit must be a positive whole number of Robux")
    await db.add_wallet(user_id, "deposit", amount, staff_id=staff_id, note=note)
    await db.add_audit("deposit_confirmed", staff_id, "user", str(user_id), {"amount": amount, "note": note})
    return await balance(db, user_id)


async def charge_for_test(db: Database, test: dict[str, Any], hosting_fee: int = 0) -> int:
    """Reserve the dev's advance when staff accept a paid/VIP test. Idempotent."""
    if test["test_type"] == "volunteer" or int(test.get("charged") or 0) > 0:
        return int(test.get("charged") or 0)
    amount = int(test.get("total_payment") or 0) + int(hosting_fee)
    host = int(test["host_id"])
    check_charge(await balance(db, host), amount)
    await db.add_wallet(host, "charge", amount, test_id=test["test_id"], note="test advance")
    await db.update_test(test["test_id"], charged=amount)
    return amount


async def refund_unused(db: Database, test: dict[str, Any], completed: int) -> int:
    """After completion, unused tester budget returns to the dev's balance (no withdrawal)."""
    if int(test.get("charged") or 0) <= 0:
        return 0
    refund = completion_refund(int(test.get("tester_count") or 0), int(test.get("per_tester_payment") or 0), completed)
    if refund:
        await db.add_wallet(int(test["host_id"]), "refund", refund, test_id=test["test_id"], note="unused tester budget")
    return refund


async def refund_cancelled(db: Database, test: dict[str, Any]) -> int:
    charged = int(test.get("charged") or 0)
    if charged > 0:
        await db.add_wallet(int(test["host_id"]), "refund", charged, test_id=test["test_id"], note="test cancelled")
        await db.update_test(test["test_id"], charged=0)
    return charged


async def add_blacklist(db: Database, user_id: int, given_by: int, now: int, days: int = 30, reason: str | None = None) -> int:
    expires = blacklist_expiry(now, days)
    await db.set_blacklist(user_id, expires, given_by, reason)
    await db.add_audit("blacklist_added", given_by, "user", str(user_id), {"expires_unix": expires, "reason": reason})
    return expires


async def is_blacklisted(db: Database, user_id: int, now: int) -> bool:
    row = await db.get_blacklist(user_id)
    return bool(row) and int(row["expires_unix"]) > int(now)


async def volunteer_reduce(db: Database, user_id: int, days: int = 1) -> int | None:
    row = await db.get_blacklist(user_id)
    if not row:
        return None
    new = reduce_blacklist(int(row["expires_unix"]), 1, days)
    await db.set_blacklist(user_id, new, int(row["given_by"]), row.get("reason"))
    return new


async def expire_blacklists(db: Database, now: int) -> list[int]:
    """Delete expired rows; caller removes the Discord role for each returned user."""
    due = [int(r["user_id"]) for r in await db.due_blacklists(now)]
    for uid in due:
        await db.remove_blacklist(uid)
        await db.add_audit("blacklist_expired", 0, "user", str(uid), None)
    return due


async def record_bug(db: Database, test: dict[str, Any], user_id: int, add: int, now: int, cap: int = 3) -> tuple[int, int]:
    if test["test_type"] == "volunteer":
        if int(test.get("locked") or 0) or is_locked(test.get("lock_unix"), now):
            raise EconomyError("This volunteer test is locked (24h after start); no more bugs are counted.")
        total, accepted = counted_bugs(await db.get_bugs(test["test_id"], user_id), add, cap)
    else:
        current = await db.get_bugs(test["test_id"], user_id)
        total, accepted = current + max(0, add), max(0, add)
    await db.set_bugs(test["test_id"], user_id, total)
    return total, accepted


async def lock_due(db: Database, now: int) -> list[str]:
    ids = []
    for test in await db.due_locks(now):
        await db.update_test(test["test_id"], locked=1)
        ids.append(test["test_id"])
    return ids


async def leaderboard(db: Database, kind: str, tz_name: str = "Asia/Kolkata", limit: int = 10) -> list[tuple[int, int]]:
    if kind == "streak":
        times = await db.completion_times()
        return rank({uid: longest_streak(ts, tz_name) for uid, ts in times.items()}, limit)
    return rank(await db.leaderboard_scores(kind), limit)


__all__ = ["DAY", "EconomyError"]
