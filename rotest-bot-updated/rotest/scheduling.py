"""Scheduling rules and Discord timestamp helpers.

Discord cannot detect a user's time zone. This bot asks each user to pick
their IANA time zone once, stores it, and always renders times as
``<t:unix:F>`` so each viewer sees the instant in *their own* local time.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ScheduleError(ValueError):
    """Invalid schedule, duration, or time zone."""


MIN_LEAD = timedelta(hours=1)
MAX_ADVANCE = timedelta(days=2)
DISCORD_TS_STYLES = frozenset("tTdDfFR")


def parse_tz(name: str) -> ZoneInfo:
    if not name or not isinstance(name, str):
        raise ScheduleError("A time zone is required")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, KeyError) as exc:
        raise ScheduleError(f"Unknown time zone: {name}") from exc


def now_in_tz(tz_name: str, *, now: datetime | None = None) -> datetime:
    tz = parse_tz(tz_name)
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        raise ScheduleError("Reference time must be timezone-aware")
    return now.astimezone(tz)


def aware(dt: datetime, tz_name: str) -> datetime:
    tz = parse_tz(tz_name)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def validate_scheduled_start(
    start: datetime,
    *,
    tz_name: str,
    now: datetime | None = None,
    min_lead: timedelta = MIN_LEAD,
    max_advance: timedelta = MAX_ADVANCE,
) -> datetime:
    """Scheduled starts must be >= 1 hour from now and <= 2 days ahead."""
    start = aware(start, tz_name)
    current = now_in_tz(tz_name, now=now)
    if start < current + min_lead:
        raise ScheduleError(
            "Scheduled starting times must be at least 1 hour after your current local time"
        )
    if start > current + max_advance:
        raise ScheduleError("Scheduled testing can be booked at most 2 days in advance")
    return start


def compute_end(
    start: datetime,
    *,
    duration_minutes: int | None = None,
    end: datetime | None = None,
    tz_name: str | None = None,
) -> tuple[datetime, int]:
    """Return ``(end, duration_minutes)`` from a duration or an explicit end."""
    if tz_name:
        start = aware(start, tz_name)
        if end is not None:
            end = aware(end, tz_name)
    if start.tzinfo is None:
        raise ScheduleError("Start time must be timezone-aware")

    if duration_minutes is not None:
        if isinstance(duration_minutes, bool) or not isinstance(duration_minutes, int):
            raise ScheduleError("Duration must be an integer number of minutes")
        if duration_minutes <= 0:
            raise ScheduleError("Duration must be greater than zero")
        computed_end = start + timedelta(minutes=duration_minutes)
        if end is not None:
            end = end if end.tzinfo else end.replace(tzinfo=start.tzinfo)
            end = end.astimezone(start.tzinfo)
            if abs((end - computed_end).total_seconds()) >= 60:
                raise ScheduleError("Ending time does not match the given duration")
        return computed_end, duration_minutes

    if end is not None:
        if end.tzinfo is None:
            end = end.replace(tzinfo=start.tzinfo)
        end = end.astimezone(start.tzinfo)
        if end <= start:
            raise ScheduleError("End time must be after the start time")
        minutes = int((end - start).total_seconds() // 60)
        if minutes <= 0:
            raise ScheduleError("Duration must be at least one minute")
        return end, minutes

    raise ScheduleError("Provide a testing duration or an ending time")


def require_paid_window(start: datetime | None, end: datetime | None) -> None:
    if start is None or end is None:
        raise ScheduleError("Paid Tests require both a starting time and an ending time")
    if end <= start:
        raise ScheduleError("End time must be after the start time")


def to_unix(dt: datetime) -> int:
    if dt.tzinfo is None:
        raise ScheduleError("Cannot convert a naive datetime to a Unix timestamp")
    return int(dt.timestamp())


def from_unix(unix: int, tz_name: str) -> datetime:
    return datetime.fromtimestamp(int(unix), tz=parse_tz(tz_name))


def discord_timestamp(unix: int, style: str = "F") -> str:
    """Render a time so each Discord client shows it in the viewer's local zone."""
    if style not in DISCORD_TS_STYLES:
        raise ScheduleError(f"Invalid Discord timestamp style: {style}")
    return f"<t:{int(unix)}:{style}>"


def parse_local_datetime(text: str, tz_name: str) -> datetime:
    if not text or not str(text).strip():
        raise ScheduleError("Enter a start time as YYYY-MM-DD HH:MM")
    raw = str(text).strip()
    tz = parse_tz(tz_name)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=tz)
        except ValueError:
            continue
    raise ScheduleError("Use the format YYYY-MM-DD HH:MM in your local time")
