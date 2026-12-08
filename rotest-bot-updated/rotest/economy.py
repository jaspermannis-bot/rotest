"""Pure rules: tester fees, dev wallet, blacklist, volunteer caps, leaderboard, permissions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

DAY = 86400


class EconomyError(ValueError):
    """Invalid wallet, fee, or moderation operation."""


# ---------- fees ----------

@dataclass(frozen=True)
class FeeConfig:
    active_tester_pct: int = 10
    default_pct: int = 20
    dev_hosting_fee: int = 0


@dataclass(frozen=True)
class TesterPayout:
    gross: int
    fee: int
    net: int
    pct: int


def tester_fee_pct(has_active_tester: bool, cfg: FeeConfig | None = None) -> int:
    cfg = cfg or FeeConfig()
    return cfg.active_tester_pct if has_active_tester else cfg.default_pct


def tester_payout(gross: int, has_active_tester: bool, cfg: FeeConfig | None = None) -> TesterPayout:
    """Fee is taken from the tester's earnings (floor), never added to the dev."""
    if isinstance(gross, bool) or not isinstance(gross, int) or gross < 0:
        raise EconomyError("Gross earnings must be a non-negative integer")
    pct = tester_fee_pct(has_active_tester, cfg)
    fee = gross * pct // 100
    return TesterPayout(gross=gross, fee=fee, net=gross - fee, pct=pct)


# ---------- dev wallet (deposits via group fund; no withdrawals) ----------

WALLET_KINDS = {"deposit", "charge", "refund"}


def wallet_balance(rows: Iterable[dict[str, Any]]) -> int:
    bal = 0
    for r in rows:
        kind, amt = r["kind"], int(r["amount"])
        if kind not in WALLET_KINDS:
            raise EconomyError(f"Unknown wallet entry kind: {kind}")
        bal += -amt if kind == "charge" else amt
    return bal


def check_charge(balance: int, amount: int) -> None:
    if amount < 0:
        raise EconomyError("Charge must be non-negative")
    if amount > balance:
        raise EconomyError(
            f"Insufficient balance: {balance} Robux available, {amount} needed "
            f"(deposit {amount - balance} more via the group fund gamepass)"
        )


def withdraw(*_: Any, **__: Any) -> None:
    raise EconomyError("Withdrawals are not allowed; leftover balance can only be used on future tests")


def completion_refund(charged_testers: int, per_tester: int, completed: int) -> int:
    """Unused tester budget goes back to the dev's balance (never cash)."""
    used = min(completed, charged_testers) * per_tester
    return max(0, charged_testers * per_tester - used)


# ---------- blacklist ----------

def blacklist_expiry(now: int, days: int = 30) -> int:
    return int(now) + days * DAY


def reduce_blacklist(expires_unix: int, volunteer_tests: int = 1, days_per_test: int = 1) -> int:
    return int(expires_unix) - volunteer_tests * days_per_test * DAY


def blacklist_expired(expires_unix: int, now: int) -> bool:
    return int(expires_unix) <= int(now)


def can_join(test_type: str, blacklisted: bool) -> bool:
    return test_type == "volunteer" or not blacklisted


# ---------- volunteer tests ----------

def counted_bugs(current: int, add: int, cap: int = 3) -> tuple[int, int]:
    """Return (new_total, accepted) with the per-tester cap applied."""
    new_total = min(cap, max(0, current) + max(0, add))
    return new_total, new_total - max(0, min(current, cap))


def lock_time(start_unix: int, hours: int = 24) -> int:
    return int(start_unix) + hours * 3600


def is_locked(lock_unix: int | None, now: int) -> bool:
    return bool(lock_unix) and int(now) >= int(lock_unix)


# ---------- leaderboard ----------

LEADERBOARDS = {
    "earned": "Most Robux earned",
    "tested": "Most games tested",
    "streak": "Longest streak (days)",
    "paid_out": "Most paid out (devs)",
}


def longest_streak(timestamps: Iterable[str], tz_name: str = "Asia/Kolkata") -> int:
    tz = ZoneInfo(tz_name)
    days: set[date] = set()
    for ts in timestamps:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        days.add(dt.astimezone(tz).date())
    best = run = 0
    prev: date | None = None
    for d in sorted(days):
        run = run + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        best = max(best, run)
        prev = d
    return best


def rank(scores: dict[int, int], limit: int = 10) -> list[tuple[int, int]]:
    """Highest first; ties broken by user ID for stable output; zeros dropped."""
    items = [(uid, v) for uid, v in scores.items() if v > 0]
    return sorted(items, key=lambda kv: (-kv[1], kv[0]))[:limit]


# ---------- permissions (duck-typed so they test without Discord) ----------

def _is_admin(member: Any) -> bool:
    perms = getattr(member, "guild_permissions", None)
    return bool(getattr(perms, "administrator", False))


def _role_ids(member: Any) -> set[int]:
    return {int(r.id) for r in getattr(member, "roles", []) or []}


def has_role_id(member: Any, role_id: int) -> bool:
    return bool(role_id) and int(role_id) in _role_ids(member)


def can_review_requests(member: Any, staff_role_ids: Iterable[int]) -> bool:
    """Staff (or admins) may accept / decline test requests."""
    if member is None:
        return False
    return _is_admin(member) or bool(_role_ids(member) & {int(i) for i in staff_role_ids})


def can_give_blacklist(member: Any, staff_role_position: int | None) -> bool:
    """Anyone whose top role sits above Staff in the role list, or an admin."""
    if member is None:
        return False
    if _is_admin(member):
        return True
    if staff_role_position is None:
        return False
    top = max((int(getattr(r, "position", 0)) for r in getattr(member, "roles", []) or []), default=0)
    return top > int(staff_role_position)
