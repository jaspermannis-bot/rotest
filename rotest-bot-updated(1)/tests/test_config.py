from rotest.config import BotConfig, config_warnings, load_config


def test_blank_ids_start_clean_and_warn():
    cfg = load_config(include_local=False)
    assert cfg.guild_id == 0
    assert cfg.channels.volunteer == 1565637249327173703
    assert cfg.channels.paid == 1565637337294184459
    assert cfg.channels.vip == 1577362888979386468
    assert cfg.channels.upcoming == 1565636991264235540
    assert cfg.channels.board == 1565636905649832046
    assert cfg.channels.request == 1565290765901627484
    assert cfg.channels.request_logs == 1577363538908020877
    assert cfg.channels.logs == 1577363538908020877
    assert cfg.channels.spotlight == 1577369800856838245
    assert cfg.channels.active == 0
    assert cfg.staff_role_ids == [1577302122721185943]
    assert cfg.active_tester_role_id == 1577302551357821068
    assert cfg.experienced_tester_role_id == 1577302477559304284
    assert cfg.blacklisted_role_id == 1577310051826143416
    assert (cfg.fees.active_tester_pct, cfg.fees.default_pct, cfg.fees.dev_hosting_fee) == (10, 20, 0)
    assert (cfg.blacklist_days, cfg.volunteer_max_bugs, cfg.volunteer_lock_hours) == (30, 3, 24)
    assert {"pc", "console", "mobile", "robux", "bug_hunter"} <= set(cfg.emojis)
    assert cfg.default_timezone == "Asia/Kolkata"
    assert not hasattr(cfg, "allow_partial_payments")
    assert cfg.vip_test.type_fee == 1000
    assert cfg.vip_test.visibility == "announce_vip_channel"
    warnings = config_warnings(cfg)
    assert any("guild_id is unset" in w for w in warnings)
    assert any("guild_id is unset" in w for w in warnings)
    assert not any("channels.volunteer is unset" in w for w in warnings)
    assert warnings  # bot still starts; callers only log these


def test_warnings_empty_when_ids_present():
    cfg = BotConfig()
    cfg.guild_id = 1
    cfg.staff_role_ids = [2]
    cfg.channels.volunteer = 3
    cfg.channels.paid = 4
    cfg.channels.active = 5
    cfg.channels.upcoming = 6
    cfg.channels.tickets_category = 7
    cfg.channels.logs = 8
    cfg.channels.vip = 9
    assert config_warnings(cfg) == []
