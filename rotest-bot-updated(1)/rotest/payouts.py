"""Weekly payout windows for pending Robux rewards."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rotest.ledger import LedgerError, Reward

_WEEK_RE = re.compile(r"^(\d{4})-?W(\d{1,2})$", re.IGNORECASE)
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


class PayoutError(ValueError):
    """Invalid payout week or empty batch."""


def _tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, KeyError) as exc:
        raise PayoutError(f"Unknown time zone: {name}") from exc


def monday_start(dt: datetime) -> datetime:
    local = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return local - timedelta(days=local.weekday())


def parse_week(
    week: str | None,
    *,
    tz_name: str = "Asia/Kolkata",
    now: datetime | None = None,
) -> tuple[datetime, datetime, str]:
    """Return ``[start, end)`` and an ISO week label (``YYYY-Www``) in ``tz_name``.

    Accepts None / ``current`` / ``this``, ``last``, ``YYYY-Www``, or ``YYYY-MM-DD``.
    """
    tz = _tz(tz_name)
    if now is None:
        current = datetime.now(tz)
    else:
        if now.tzinfo is None:
            raise PayoutError("Reference time must be timezone-aware")
        current = now.astimezone(tz)

    raw = (week or "current").strip()
    key = raw.lower()
    if key in {"", "current", "this"}:
        start = monday_start(current)
    elif key in {"last", "previous"}:
        start = monday_start(current) - timedelta(days=7)
    elif (match := _WEEK_RE.fullmatch(raw.replace(" ", ""))) is not None:
        year, num = int(match.group(1)), int(match.group(2))
        if num < 1 or num > 53:
            raise PayoutError("ISO week number must be between 1 and 53")
        try:
            start = datetime.fromisocalendar(year, num, 1).replace(tzinfo=tz)
        except ValueError as exc:
            raise PayoutError(f"Invalid ISO week: {raw}") from exc
    elif (match := _DATE_RE.fullmatch(raw)) is not None:
        start = monday_start(
            datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=tz)
        )
    else:
        raise PayoutError("Week must be current, last, YYYY-Www, or a YYYY-MM-DD date")

    end = start + timedelta(days=7)
    iso_year, iso_week, _ = start.isocalendar()
    return start, end, f"{iso_year}-W{iso_week:02d}"


def isoformat_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def in_week(created_at: str, start: datetime, end: datetime) -> bool:
    try:
        value = datetime.fromisoformat(created_at)
    except ValueError:
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return start <= value < end


def pending_in_week(rows: list[dict], start: datetime, end: datetime) -> list[dict]:
    return [row for row in rows if int(row.get("pending") or 0) > 0 and in_week(str(row.get("created_at") or ""), start, end)]


def parse_user_ids(*parts: object) -> list[int]:
    """Collect user IDs from discord.User-like objects, mentions, and comma/space lists."""
    found: list[int] = []
    seen: set[int] = set()

    def add(value: int) -> None:
        if value not in seen:
            seen.add(value)
            found.append(value)

    for part in parts:
        if part is None or part is False:
            continue
        if hasattr(part, "id") and not isinstance(part, (str, bytes, int)):
            add(int(part.id))
            continue
        if isinstance(part, int) and not isinstance(part, bool):
            add(part)
            continue
        text = str(part)
        for token in re.split(r"[,\s]+", text):
            token = token.strip()
            if not token:
                continue
            match = re.fullmatch(r"<@!?(\d+)>", token)
            if match:
                add(int(match.group(1)))
                continue
            if token.isdigit():
                add(int(token))
    return found


def reward_from_row(row: dict) -> Reward:
    return Reward(
        reward_id=row["reward_id"],
        test_id=row["test_id"],
        user_id=int(row["user_id"]),
        amount=int(row["amount"]),
        pending=int(row["pending"]),
        paid=int(row["paid"]),
    )


def csv_lines(rows: list[dict]) -> str:
    header = "reward_id,test_id,user_id,username,amount,pending,paid,created_at"
    lines = [header]
    for row in rows:
        username = str(row.get("username") or "").replace('"', '""')
        lines.append(
            ",".join(
                [
                    str(row.get("reward_id") or ""),
                    str(row.get("test_id") or ""),
                    str(row.get("user_id") or ""),
                    f'"{username}"',
                    str(int(row.get("amount") or 0)),
                    str(int(row.get("pending") or 0)),
                    str(int(row.get("paid") or 0)),
                    str(row.get("created_at") or ""),
                ]
            )
        )
    return "\n".join(lines) + "\n"
