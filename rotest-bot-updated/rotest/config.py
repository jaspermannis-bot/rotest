"""Load YAML config with optional environment overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from rotest.economy import FeeConfig
from rotest.pricing import PriceConfig

ROOT = Path(__file__).resolve().parent.parent


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return data if isinstance(data, dict) else {}


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in overlay.items():
        if value is None:
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out



def _int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    return int(value)


def _int_list(value: Any) -> list[int]:
    if not value:
        return []
    return [int(v) for v in value]


@dataclass
class ChannelConfig:
    volunteer: int = 0
    paid: int = 0
    vip: int = 0
    active: int = 0
    upcoming: int = 0
    tickets_category: int = 0
    request: int = 0
    request_logs: int = 0
    logs: int = 0
    board: int = 0
    spotlight: int = 0

    @property
    def private(self) -> int:  # legacy alias
        return self.vip

    @private.setter
    def private(self, value: int) -> None:
        self.vip = value


@dataclass
class VipTestConfig:
    enabled: bool = True
    min_testers: int = 3
    max_testers: int = 10
    min_payment: int = 750
    instant_fee: int = 0  # Instant is free inside VIP
    mod_list_enabled: bool = True
    mod_list_fee: int = 500
    type_fee: int = 1000
    require_schedule: bool = True
    visibility: str = "announce_vip_channel"
    auto_create_channel: bool = True
    channel_name: str = "vip-tests"

    def price_config(self) -> PriceConfig:
        return PriceConfig(
            min_testers=self.min_testers,
            max_testers=self.max_testers,
            min_payment=self.min_payment,
            instant_fee=self.instant_fee,
            mod_list_fee=self.mod_list_fee,
            mod_list_enabled=self.mod_list_enabled,
            type_fee=self.type_fee,
            name="VIP Test",
        )


DEFAULT_ROLE_IDS = {
    "staff": 1577302122721185943,
    "active_tester": 1577302551357821068,
    "experienced_tester": 1577302477559304284,
    "blacklisted": 1577310051826143416,
}

DEFAULT_EMOJIS = {
    "pc": "", "console": "", "mobile": "", "robux": "", "bug_hunter": "",
    "bugs_trello": "", "reward_list": "", "test_summary": "", "instant": "",
    "scheduled": "", "calendar": "", "clock": "", "wallet": "", "support": "",
    "back": "", "next": "", "confirm": "", "group": "", "decline": "", "pending": "",
    "rocket": "", "verified": "", "vip": "", "star": "", "spotlight": "", "medal": "", "achievements": "",
    "leaderboard": "", "settings": "",
    "members": "", "deal": "", "hourglass": "", "tick": "", "cross": "", "waiting": "", "suggestion": "",
}

DEFAULT_REWARD_OPTIONS = [100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700, 750, 800, 850,
                          900, 950, 1000, 1200, 1500, 2000]

DEFAULT_SERVICES = {"bugs_trello": 1000, "reward_list": 500, "test_summary": 200, "instant_test": 500}


@dataclass
class BotConfig:
    token: str = ""
    guild_id: int = 0
    channels: ChannelConfig = field(default_factory=ChannelConfig)
    staff_role_ids: list[int] = field(default_factory=list)
    active_tester_role_name: str = "Active Tester"
    experienced_tester_role_name: str = "Experienced Tester"
    prices: PriceConfig = field(default_factory=PriceConfig)
    vip_test: VipTestConfig = field(default_factory=VipTestConfig)
    auto_approve: bool = False
    wizard_timeout_seconds: int = 600
    default_timezone: str = "Asia/Kolkata"
    completions_for_active_tester: int = 5
    database_path: str = "rotest.db"
    listing_loop_seconds: int = 30
    health_port: int = 8080
    active_tester_role_id: int = DEFAULT_ROLE_IDS["active_tester"]
    experienced_tester_role_id: int = DEFAULT_ROLE_IDS["experienced_tester"]
    staff_role_id: int = DEFAULT_ROLE_IDS["staff"]
    blacklisted_role_id: int = DEFAULT_ROLE_IDS["blacklisted"]
    fees: FeeConfig = field(default_factory=FeeConfig)
    blacklist_days: int = 30
    blacklist_volunteer_reduction_days: int = 1
    volunteer_max_bugs: int = 3
    volunteer_lock_hours: int = 24
    moderation_loop_seconds: int = 60
    services: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_SERVICES))
    deposit_url: str = ""
    group_url: str = "https://www.roblox.com/share/g/373369947"
    trial_staff_role_id: int = 0
    sample_urls: dict[str, str] = field(default_factory=dict)
    schedule_slots: list[str] = field(default_factory=list)
    emojis: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_EMOJIS))
    reward_options: list[int] = field(default_factory=lambda: list(DEFAULT_REWARD_OPTIONS))
    spotlight_day: int = 1              # day of month to post (in default_timezone, IST)
    spotlight_time: str = "10:00"
    achievements: dict[str, tuple[str, str, int]] = field(default_factory=dict)  # empty = built-in set
    achievement_dm: bool = True
    dm_enabled: bool = True
    dm_templates: dict[str, str] = field(default_factory=dict)
    active_reminder_count: int = 3
    active_reminder_interval_days: int = 7
    starting_soon_minutes: int = 30
    welcome_enabled: bool = False
    welcome_channels: dict[str, str] = field(default_factory=dict)

    def emoji(self, key: str, fallback: str = "") -> str:
        return self.emojis.get(key) or fallback

    @property
    def private_test(self) -> "VipTestConfig":  # legacy alias
        return self.vip_test

    def price_for(self, test_type: str) -> PriceConfig:
        if normalize_type(test_type) == "vip":
            return self.vip_test.price_config()
        return self.prices


def normalize_type(test_type: str | None) -> str | None:
    """Legacy 'private' tests are VIP tests."""
    return "vip" if test_type == "private" else test_type


def normalize_visibility(value: Any) -> str:
    v = str(value or "announce_vip_channel")
    return "announce_vip_channel" if v == "announce_private_channel" else v


def config_warnings(cfg: BotConfig) -> list[str]:
    """Human-readable warnings for unset IDs. The bot still starts."""
    warnings: list[str] = []
    if not cfg.guild_id:
        warnings.append("guild_id is unset; slash commands will sync globally (can take up to an hour).")
    for name in ("volunteer", "paid", "upcoming"):
        if not getattr(cfg.channels, name):
            warnings.append(f"channels.{name} is unset; related posting will be skipped until it is set.")
    if not cfg.channels.board and not cfg.channels.active:
        warnings.append("channels.board and channels.active are unset; the live list of active tests will be skipped.")
    if not cfg.channels.request and not cfg.channels.tickets_category:
        warnings.append("channels.request is unset; test/deposit tickets cannot be created.")
    if cfg.vip_test.enabled and cfg.vip_test.visibility == "announce_vip_channel":
        if not cfg.channels.vip:
            if cfg.vip_test.auto_create_channel:
                warnings.append(
                    "channels.vip is unset; the bot will try to auto-create a role-locked "
                    f"#{cfg.vip_test.channel_name} channel for Experienced Testers."
                )
            else:
                warnings.append("channels.vip is unset; VIP Test announcements will be skipped.")
    if not cfg.staff_role_ids:
        warnings.append("roles.staff is empty; only Discord administrators will be treated as staff.")
    if not cfg.channels.logs:
        warnings.append("channels.logs is unset; admin actions will still be stored in the database.")
    return warnings


def load_config(
    config_path: Path | str | None = None,
    env_path: Path | str | None = None,
    *,
    include_local: bool = True,
) -> BotConfig:
    load_dotenv(env_path or ROOT / ".env")
    path = Path(config_path) if config_path else ROOT / "config.yaml"
    raw = _read_yaml(path)
    local = ROOT / "config.local.yaml"
    if include_local and local.exists() and Path(path).resolve() == (ROOT / "config.yaml").resolve():
        raw = _deep_merge(raw, _read_yaml(local))

    ch = raw.get("channels") or {}
    roles = raw.get("roles") or {}
    prices = raw.get("prices") or {}
    private = raw.get("vip_test") or raw.get("private_test") or {}  # legacy key accepted
    settings = raw.get("settings") or {}
    fees = raw.get("fees") or {}
    bl = raw.get("blacklist") or {}
    vol = raw.get("volunteer") or {}
    pay = raw.get("payments") or {}
    nt = raw.get("notifications") or {}
    staff_ids = _int_list(roles.get("staff")) or [DEFAULT_ROLE_IDS["staff"]]

    token = os.environ.get("DISCORD_TOKEN") or os.environ.get("ROTEST_DISCORD_TOKEN") or raw.get("token") or ""
    guild_id = _int(os.environ.get("GUILD_ID") or raw.get("guild_id") or 0)
    db_path = os.environ.get("DATABASE_PATH") or settings.get("database_path") or "rotest.db"

    return BotConfig(
        token=str(token),
        guild_id=guild_id,
        channels=ChannelConfig(
            volunteer=_int(ch.get("volunteer")),
            paid=_int(ch.get("paid")),
            vip=_int(ch.get("vip") or ch.get("private")),
            active=_int(ch.get("active")),
            upcoming=_int(ch.get("upcoming")),
            tickets_category=_int(ch.get("tickets_category") or ch.get("request")),
            request=_int(ch.get("request") or ch.get("tickets_category")),
            request_logs=_int(ch.get("request_logs") or ch.get("logs")),
            logs=_int(ch.get("logs") or ch.get("request_logs")),
            board=_int(ch.get("board")),
            spotlight=_int(ch.get("spotlight")),
        ),
        staff_role_ids=staff_ids,
        staff_role_id=_int(roles.get("staff_id"), staff_ids[0]),
        active_tester_role_id=_int(roles.get("active_tester_id"), DEFAULT_ROLE_IDS["active_tester"]),
        experienced_tester_role_id=_int(roles.get("experienced_tester_id"), DEFAULT_ROLE_IDS["experienced_tester"]),
        blacklisted_role_id=_int(roles.get("blacklisted_id"), DEFAULT_ROLE_IDS["blacklisted"]),
        fees=FeeConfig(
            active_tester_pct=_int(fees.get("active_tester_pct"), 10),
            default_pct=_int(fees.get("default_pct"), 20),
            dev_hosting_fee=_int(fees.get("dev_hosting_fee"), 0),
        ),
        blacklist_days=_int(bl.get("days"), 30),
        blacklist_volunteer_reduction_days=_int(bl.get("volunteer_reduction_days"), 1),
        volunteer_max_bugs=_int(vol.get("max_bugs_per_tester"), 3),
        volunteer_lock_hours=_int(vol.get("auto_lock_hours"), 24),
        moderation_loop_seconds=_int(settings.get("moderation_loop_seconds"), 60),
        services={**DEFAULT_SERVICES, **{k: int(v) for k, v in (raw.get("services") or {}).items() if v is not None}},
        deposit_url=str(pay.get("deposit_url") or ""),
        group_url=str(pay.get("group_url") or "https://www.roblox.com/share/g/373369947"),
        trial_staff_role_id=_int(roles.get("trial_staff_id")),
        sample_urls={k: str(v) for k, v in (pay.get("sample_urls") or {}).items() if v},
        schedule_slots=[str(x) for x in (raw.get("schedule_slots") or [])],
        spotlight_day=_int((raw.get("spotlight") or {}).get("day"), 1),
        spotlight_time=str((raw.get("spotlight") or {}).get("time") or "10:00"),
        achievements={str(k): (str(v["label"]), str(v["metric"]), int(v["threshold"]))
                      for k, v in (raw.get("achievements") or {}).items() if v},
        achievement_dm=bool(nt.get("achievement_dm", True)),
        dm_enabled=bool(nt.get("enabled", True)),
        dm_templates={k: str(v) for k, v in (nt.get("templates") or {}).items() if v},
        active_reminder_count=_int(nt.get("active_reminder_count"), 3),
        active_reminder_interval_days=_int(nt.get("active_reminder_interval_days"), 7),
        starting_soon_minutes=_int(nt.get("starting_soon_minutes"), 30),
        welcome_enabled=bool(nt.get("welcome_enabled", False)),
        welcome_channels={k: str(v) for k, v in (nt.get("welcome_channels") or {}).items() if v},
        emojis={**DEFAULT_EMOJIS, **{k: str(v) for k, v in (raw.get("emojis") or {}).items() if v}},
        active_tester_role_name=str(roles.get("active_tester") or "Active Tester"),
        experienced_tester_role_name=str(roles.get("experienced_tester") or "Experienced Tester"),
        prices=PriceConfig(
            min_testers=_int(prices.get("min_testers"), 5),
            max_testers=_int(prices.get("max_testers"), 20),
            min_payment=_int(prices.get("min_payment"), 100),
            instant_fee=_int(prices.get("instant_fee"), 500),
            mod_list_fee=_int(prices.get("mod_list_fee"), 500),
            mod_list_enabled=True,
        ),
        reward_options=[int(x) for x in (raw.get("reward_options") or DEFAULT_REWARD_OPTIONS)],
        vip_test=VipTestConfig(
            enabled=bool(private.get("enabled", True)),
            min_testers=_int(private.get("min_testers"), 3),
            max_testers=_int(private.get("max_testers"), 10),
            min_payment=_int(private.get("min_payment"), 750),
            instant_fee=_int(private.get("instant_fee"), 0),
            mod_list_enabled=bool(private.get("mod_list_enabled", True)),
            mod_list_fee=_int(private.get("mod_list_fee"), 500),
            type_fee=_int(private.get("type_fee"), 1000),
            require_schedule=bool(private.get("require_schedule", True)),
            visibility=normalize_visibility(private.get("visibility")),
            auto_create_channel=bool(private.get("auto_create_channel", True)),
            channel_name=str(private.get("channel_name") or "vip-tests"),
        ),
        auto_approve=bool(settings.get("auto_approve", False)),
        wizard_timeout_seconds=_int(settings.get("wizard_timeout_seconds"), 600),
        default_timezone=str(settings.get("default_timezone") or "Asia/Kolkata"),
        completions_for_active_tester=_int(settings.get("completions_for_active_tester"), 5),
        database_path=str(db_path),
        listing_loop_seconds=_int(settings.get("listing_loop_seconds"), 30),
        health_port=_int(settings.get("health_port"), 8080),
    )
