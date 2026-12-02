from datetime import datetime

import pytest

from rotest.payouts import (
    PayoutError,
    csv_lines,
    in_week,
    parse_user_ids,
    parse_week,
    pending_in_week,
)

TZ = "Asia/Kolkata"
NOW = datetime(2026, 11, 30, 22, 45, tzinfo=__import__("zoneinfo").ZoneInfo(TZ))


def test_parse_week_current_last_and_iso():
    start, end, label = parse_week(None, tz_name=TZ, now=NOW)
    # 2026-11-30 is a Monday, so current week starts that day
    assert label == "2026-W49"
    assert start.weekday() == 0
    assert (end - start).days == 7
    assert start.hour == 0

    last_start, _, last_label = parse_week("last", tz_name=TZ, now=NOW)
    assert last_label == "2026-W48"
    assert last_start == start.replace(day=23) or (start - __import__("datetime").timedelta(days=7))
    assert (start - last_start).days == 7

    iso_start, _, iso_label = parse_week("2026-W49", tz_name=TZ, now=NOW)
    assert iso_label == "2026-W49"
    assert iso_start.date() == start.date()

    dated, _, dated_label = parse_week("2026-12-02", tz_name=TZ, now=NOW)
    assert dated_label == "2026-W49"
    assert dated.date() == start.date()


def test_parse_week_rejects_bad_input():
    with pytest.raises(PayoutError):
        parse_week("soon", tz_name=TZ, now=NOW)
    with pytest.raises(PayoutError):
        parse_week("2026-W99", tz_name=TZ, now=NOW)


def test_pending_filter_and_csv():
    start, end, _ = parse_week("2026-W49", tz_name=TZ, now=NOW)
    rows = [
        {"reward_id": "RW-1", "test_id": "RT-1", "user_id": 1, "username": "ann", "amount": 100, "pending": 100, "paid": 0, "created_at": "2026-11-30T04:30:00+00:00"},
        {"reward_id": "RW-2", "test_id": "RT-2", "user_id": 2, "username": "bob", "amount": 50, "pending": 0, "paid": 50, "created_at": "2026-11-30T04:30:00+00:00"},
        {"reward_id": "RW-3", "test_id": "RT-3", "user_id": 3, "username": "cam", "amount": 80, "pending": 80, "paid": 0, "created_at": "2026-11-20T04:30:00+00:00"},
    ]
    pending = pending_in_week(rows, start, end)
    assert [r["reward_id"] for r in pending] == ["RW-1"]
    assert in_week("2026-11-30T04:30:00+00:00", start, end) is True
    csv = csv_lines(pending)
    assert csv.startswith("reward_id,test_id,user_id,username")
    assert "RW-1" in csv and "ann" in csv


def test_parse_user_ids():
    class User:
        def __init__(self, id):
            self.id = id

    assert parse_user_ids(User(11), "<@22>, 33 44") == [11, 22, 33, 44]
    assert parse_user_ids(None, "") == []
