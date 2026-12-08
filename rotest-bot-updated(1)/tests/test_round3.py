"""VIP rename + back-compat, VIP fee/bounds/minimums, reward options + custom amount."""

import asyncio
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from rotest.config import BotConfig, VipTestConfig, load_config, normalize_type
from rotest.db import Database
from rotest.pricing import PricingError, calculate_total, reward_choices
from rotest.util import type_label
from rotest.wizard import RequestDraft, apply_reward

OPTS = [100, 150, 200, 250, 300, 350, 400, 450, 500, 550, 600, 650, 700, 750, 800, 850, 900, 950, 1000, 1200, 1500, 2000]


def test_vip_defaults_from_config():
    cfg = load_config(include_local=False)
    v = cfg.vip_test
    assert (v.type_fee, v.min_testers, v.max_testers, v.min_payment) == (1000, 3, 10, 750)
    assert cfg.prices.min_payment == 100 and cfg.prices.instant_fee == 500 and v.instant_fee == 0
    assert cfg.reward_options == OPTS
    assert type_label("vip") == "VIP Test"
    assert cfg.price_for("private") is not None and cfg.price_for("private").type_fee == 1000


def test_legacy_private_config_keys_still_load(tmp_path):
    p = tmp_path / "old.yaml"
    p.write_text("channels:\n  private: 42\nprivate_test:\n  type_fee: 900\n  min_testers: 4\n"
                 "  visibility: announce_private_channel\n", encoding="utf-8")
    cfg = load_config(p, include_local=False)
    assert cfg.channels.vip == 42 and cfg.channels.private == 42
    assert cfg.vip_test.type_fee == 900 and cfg.private_test.min_testers == 4
    assert cfg.vip_test.visibility == "announce_vip_channel"
    assert normalize_type("private") == "vip" and normalize_type("paid") == "paid"


def test_legacy_private_rows_migrate_to_vip():
    async def go():
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            db = Database(path); await db.connect()
            await db.create_test({"test_id": "RT-1", "test_type": "vip", "status": "active", "host_id": 1,
                                  "game_name": "G", "game_link": "https://x.y", "looking_for": "l",
                                  "requirements": "r", "platforms": [], "instant_fee": 0, "mod_list_fee": 0,
                                  "per_tester_payment": 750, "tester_subtotal": 0, "total_payment": 0, "type_fee": 1000})
            await db.close()
            con = sqlite3.connect(path); con.execute("UPDATE tests SET test_type='private'"); con.commit(); con.close()
            db = Database(path); await db.connect()  # restart runs migration
            try:
                assert (await db.get_test("RT-1"))["test_type"] == "vip"
                async with db.db.execute("SELECT COUNT(*) FROM tests WHERE test_type='private'") as cur:
                    assert (await cur.fetchone())[0] == 0
            finally:
                await db.close()
    asyncio.run(go())


def test_vip_fee_bounds_and_minimums():
    vip = VipTestConfig().price_config()
    assert calculate_total(3, 750, cfg=vip, test_type="vip").total == 3 * 750 + 1000
    assert calculate_total(10, 750, cfg=vip, test_type="vip").tester_subtotal == 7500
    for n in (2, 11):
        with pytest.raises(PricingError, match="VIP Test tester count must be between 3 and 10"):
            calculate_total(n, 750, cfg=vip, test_type="vip")
    with pytest.raises(PricingError, match="VIP Test reward must be at least 750 Robux per tester"):
        calculate_total(5, 700, cfg=vip, test_type="vip")
    with pytest.raises(PricingError, match="Paid Test reward must be at least 100 Robux per tester"):
        calculate_total(5, 99)
    assert calculate_total(5, 100).total == 500


def test_reward_options_and_custom_amount():
    assert reward_choices(OPTS, 100) == OPTS and len(OPTS) + 1 <= 25
    assert reward_choices(OPTS, 750) == [750, 800, 850, 900, 950, 1000, 1200, 1500, 2000]
    assert len(reward_choices(list(range(100, 5000, 100)), 100)) == 24  # leaves room for Custom
    bot = NS(cfg=BotConfig())
    vip = RequestDraft(user_id=1, username="u", test_type="vip", tester_count=3)
    apply_reward(bot, vip, 775)  # custom amount above VIP minimum
    assert vip.per_tester_payment == 775
    with pytest.raises(PricingError, match="at least 750"):
        apply_reward(bot, vip, 500)
    paid = RequestDraft(user_id=1, username="u", test_type="paid", tester_count=5)
    apply_reward(bot, paid, 125)
    assert paid.per_tester_payment == 125
    with pytest.raises(PricingError, match="at least 100"):
        apply_reward(bot, paid, 50)


def test_config_emojis_parse_and_render_in_components():
    import discord

    from rotest import ui

    cfg = load_config(include_local=False)
    filled = {k: v for k, v in cfg.emojis.items() if v}
    assert len(filled) >= 20 and cfg.emojis["pc"] == "<:pc:1577326784859607222>"
    for key, raw in filled.items():
        e = discord.PartialEmoji.from_str(raw)
        assert e.id and e.name and str(e) == raw, key

    async def go():
        bot = NS(cfg=cfg)
        cfg.schedule_slots = ["Sat 18:00 IST"]
        ids = lambda view: {getattr(getattr(c, "emoji", None), "id", None) for c in view.children}
        assert 1577331942041321574 in ids(ui.PaidServicesView(bot))  # robux on price buttons
        assert ui.ScheduledTestView(bot).children[0].label == "Request a Test"
        st = ui.FormState(user_id=1, platforms={"PC"})
        assert {1577326784859607222, 1577326820444082286, 1577326745336680510, 1577327030767325369,
                1577324376867475517} <= ids(ui.RequestFormView(bot, st))
        assert {1577327135092248689, 1577325109549465692} <= ids(ui.CheckoutView(bot, "RT-1"))
        close = ui.ScheduledCloseView(bot).children[0]
        assert close.options[0].emoji.id == 1577324020586647603
        assert "<:robux:1577331942041321574>" in ui.form_embed(bot, ui.FormState(user_id=1, reward_amount=100)).fields[1].value
        assert ui.scheduled_embed(bot).title.startswith("<:hourglass:")

    asyncio.run(go())


def test_round6_vip_instant_free_and_new_emojis():
    import discord

    from rotest import ui
    from rotest.wizard import WizardView

    cfg = load_config(include_local=False)
    vip, paid = cfg.price_for("vip"), cfg.price_for("paid")
    assert calculate_total(3, 750, instant=True, cfg=vip, test_type="vip").instant_fee == 0
    assert calculate_total(3, 750, instant=True, cfg=vip, test_type="vip").total == 2250 + 1000
    assert calculate_total(5, 100, instant=True, cfg=paid).instant_fee == 500
    assert calculate_total(3, 750, instant=True, mod_list=True, cfg=vip, test_type="vip").mod_list_fee == 500
    assert cfg.vip_test.require_schedule is True
    want = {"calendar": 1577345349335646290, "instant": 1577345266871312454, "verified": 1577345220817977455,
            "vip": 1577326518319841413, "spotlight": 1577326557205364908, "achievements": 1577326613442339000,
            "leaderboard": 1577326613442339000, "settings": 1577323609633067252, "back": 1577349400211095634,
            "next": 1577349717325783183}
    for key, eid in want.items():
        e = discord.PartialEmoji.from_str(cfg.emojis[key])
        assert e.id == eid and str(e) == cfg.emojis[key], key

    async def go():
        bot = NS(cfg=cfg, drafts={})
        cfg.schedule_slots = ["Sat 18:00 IST"]
        ids = lambda v: {getattr(getattr(c, "emoji", None), "id", None) for c in v.children}
        assert want["calendar"] in ids(ui.ScheduledTestView(bot))
        assert want["instant"] in ids(ui.InstantTestView(bot))
        form = ui.RequestFormView(bot, ui.FormState(user_id=1))
        assert {want["back"], want["next"]} <= ids(form)
        assert any(o.emoji and o.emoji.id == want["vip"] for o in form.children[0].options)
        draft = RequestDraft(user_id=1, username="u", step="type")
        wiz = WizardView(bot, draft)
        assert any(o.emoji and o.emoji.id == want["vip"] for c in wiz.children for o in getattr(c, "options", []))
        draft.step = "game"
        assert want["back"] in ids(WizardView(bot, draft))
        assert ui.scheduled_embed(bot).description.startswith("<:calendar:")

    asyncio.run(go())
