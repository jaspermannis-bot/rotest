"""Curated IANA time zones for the one-time Discord dropdown picker.

Discord cannot auto-detect a member's time zone. Users pick one of these
zones (or type an IANA name). Stored per user and reused on later requests.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

TZ_REGIONS: dict[str, list[str]] = {
    "UTC": ["UTC"],
    "North America": [
        "America/New_York",
        "America/Chicago",
        "America/Denver",
        "America/Los_Angeles",
        "America/Phoenix",
        "America/Anchorage",
        "America/Toronto",
        "America/Vancouver",
        "America/Edmonton",
        "America/Halifax",
        "America/Mexico_City",
        "Pacific/Honolulu",
    ],
    "South America": [
        "America/Sao_Paulo",
        "America/Argentina/Buenos_Aires",
        "America/Bogota",
        "America/Lima",
        "America/Santiago",
        "America/Caracas",
    ],
    "Europe": [
        "Europe/London",
        "Europe/Dublin",
        "Europe/Lisbon",
        "Europe/Paris",
        "Europe/Berlin",
        "Europe/Amsterdam",
        "Europe/Rome",
        "Europe/Madrid",
        "Europe/Warsaw",
        "Europe/Athens",
        "Europe/Helsinki",
        "Europe/Bucharest",
        "Europe/Moscow",
        "Europe/Istanbul",
    ],
    "Africa": [
        "Africa/Cairo",
        "Africa/Johannesburg",
        "Africa/Lagos",
        "Africa/Nairobi",
        "Africa/Casablanca",
    ],
    "Middle East": [
        "Asia/Dubai",
        "Asia/Riyadh",
        "Asia/Tehran",
        "Asia/Jerusalem",
        "Asia/Baghdad",
    ],
    "Asia": [
        "Asia/Kolkata",
        "Asia/Karachi",
        "Asia/Dhaka",
        "Asia/Bangkok",
        "Asia/Jakarta",
        "Asia/Singapore",
        "Asia/Shanghai",
        "Asia/Hong_Kong",
        "Asia/Taipei",
        "Asia/Tokyo",
        "Asia/Seoul",
        "Asia/Manila",
    ],
    "Australia & Pacific": [
        "Australia/Sydney",
        "Australia/Melbourne",
        "Australia/Brisbane",
        "Australia/Perth",
        "Australia/Adelaide",
        "Pacific/Auckland",
        "Pacific/Fiji",
    ],
}

# Discord string selects allow at most 25 options.
assert all(len(v) <= 25 for v in TZ_REGIONS.values())
assert len(TZ_REGIONS) <= 25


def all_listed_zones() -> set[str]:
    return {z for zones in TZ_REGIONS.values() for z in zones}


def is_valid_tz(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, KeyError, TypeError):
        return False
