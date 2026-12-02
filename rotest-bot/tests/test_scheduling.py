from datetime import datetime, timedelta, timezone

import pytest

from rotest.scheduling import (
    MAX_ADVANCE,
    MIN_LEAD,
    ScheduleError,
    compute_end,
    discord_timestamp,
    parse_local_datetime,
    parse_tz,
    require_paid_window,
    to_unix,
    validate_scheduled_start,
)


TZ = "Asia/Kolkata"
NOW = datetime(2026, 11, 30, 22, 45, tzinfo=parse_tz(TZ))


def test_scheduled_start_min_lead_and_max_advance():
    ok = validate_scheduled_start(
        NOW + timedelta(hours=1, minutes=1), tz_name=TZ, now=NOW
    )
    assert ok.tzinfo is not None

    with pytest.raises(ScheduleError, match="1 hour"):
        validate_scheduled_start(NOW + timedelta(minutes=59), tz_name=TZ, now=NOW)

    with pytest.raises(ScheduleError, match="2 days"):
        validate_scheduled_start(NOW + timedelta(days=2, minutes=1), tz_name=TZ, now=NOW)

    edge = validate_scheduled_start(NOW + MAX_ADVANCE, tz_name=TZ, now=NOW)
    assert to_unix(edge) == to_unix(NOW + MAX_ADVANCE)


def test_start_exactly_one_hour_is_valid():
    start = validate_scheduled_start(NOW + MIN_LEAD, tz_name=TZ, now=NOW)
    assert to_unix(start) == to_unix(NOW + MIN_LEAD)


def test_compute_end_from_duration_and_explicit_end():
    start = NOW + timedelta(hours=2)
    end, minutes = compute_end(start, duration_minutes=90)
    assert minutes == 90
    assert end == start + timedelta(minutes=90)

    end2, minutes2 = compute_end(start, end=start + timedelta(hours=3))
    assert minutes2 == 180
    assert end2 == start + timedelta(hours=3)

    with pytest.raises(ScheduleError, match="greater than zero"):
        compute_end(start, duration_minutes=0)
    with pytest.raises(ScheduleError, match="after the start"):
        compute_end(start, end=start)
    with pytest.raises(ScheduleError, match="duration or an ending"):
        compute_end(start)


def test_paid_tests_require_start_and_end():
    start = NOW + timedelta(hours=2)
    end = start + timedelta(hours=1)
    require_paid_window(start, end)
    with pytest.raises(ScheduleError, match="starting time and an ending time"):
        require_paid_window(start, None)
    with pytest.raises(ScheduleError, match="starting time and an ending time"):
        require_paid_window(None, end)


def test_discord_timestamp_and_local_parse():
    assert discord_timestamp(1733000000, "F") == "<t:1733000000:F>"
    assert discord_timestamp(1733000000, "R") == "<t:1733000000:R>"
    with pytest.raises(ScheduleError, match="style"):
        discord_timestamp(1, "X")

    parsed = parse_local_datetime("2026-12-01 12:30", TZ)
    assert parsed.hour == 12
    assert parsed.minute == 30
    assert str(parsed.tzinfo) == "Asia/Kolkata"
    with pytest.raises(ScheduleError, match="YYYY-MM-DD"):
        parse_local_datetime("01-12-2026 12:30", TZ)


def test_unknown_timezone():
    with pytest.raises(ScheduleError, match="Unknown time zone"):
        parse_tz("Not/A_Zone")
