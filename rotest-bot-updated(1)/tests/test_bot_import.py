"""The bot must import and build its command tree without a Discord token."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

os.environ["ROTEST_TESTING"] = "1"

from rotest.bot import create_bot
from rotest.config import load_config
from rotest.db import Database

EXPECTED_COMMANDS = {
    "test-request",
    "test-edit",
    "test-approve",
    "test-complete",
    "test-cancel",
    "test-join",
    "test-leave",
    "test-info",
    "profile",
    "mark-paid",
    "mark-paid-batch",
    "payout-list",
    "test-decline",
    "balance",
    "deposit-confirm",
    "checkout",
    "panel",
    "request-form",
    "blacklist",
    "bug-add",
    "leaderboard",
    "list-emojis",
    "resume",
    "mytests",
    "deposit-ticket",
}

REMOVED_COMMANDS = {"set-timezone"}


def test_bot_imports_and_command_tree_builds_without_token() -> None:
    async def run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(include_local=False)
            cfg.token = ""
            cfg.database_path = str(Path(tmp) / "test.db")
            bot = create_bot(cfg, Database(cfg.database_path), testing=True)
            assert bot.cfg.token == ""
            await bot.setup_hook()
            names = {command.name for command in bot.tree.get_commands()}
            missing = EXPECTED_COMMANDS - names
            assert not missing, f"Missing slash commands: {missing}"
            assert not (names & REMOVED_COMMANDS), f"Removed commands still registered: {names & REMOVED_COMMANDS}"
            await bot.close()

    asyncio.run(run())


def test_startup_smoke_with_dummy_token_and_mocked_client(monkeypatch) -> None:
    """bot.py main() reaches client.run() with a dummy token; nothing connects to Discord."""
    import bot as entry
    from rotest import bot as botmod

    calls = {}
    monkeypatch.setenv("DISCORD_TOKEN", "dummy-token-not-real")
    monkeypatch.setenv("DATABASE_PATH", str(Path(tempfile.mkdtemp()) / "smoke.db"))
    monkeypatch.setattr(botmod.RoTestBot, "run", lambda self, token, **kw: calls.setdefault("token", token))
    entry.main()
    assert calls["token"] == "dummy-token-not-real"


def test_ui_panels_build() -> None:
    from types import SimpleNamespace as NS

    from rotest import ui
    from rotest.config import BotConfig

    async def run() -> None:
        cfg = BotConfig()
        cfg.schedule_slots = ["Sat 18:00 IST", "Sun 20:00 IST"]
        cfg.emojis["robux"] = "<:robux:123456789012345678>"
        fake = NS(cfg=cfg)
        for embed_fn, view_cls in (
            (ui.services_embed, ui.PaidServicesView),
            (ui.instant_embed, ui.InstantTestView),
            (ui.scheduled_embed, ui.ScheduledTestView),
            (ui.close_embed, ui.ScheduledCloseView),
        ):
            assert embed_fn(fake).title
            assert view_cls(fake).children
        st = ui.FormState(user_id=1)
        assert len(ui.form_embed(fake, st).fields) == 8
        assert ui.RequestFormView(fake, st).children
        svc = ui.PaidServicesView(fake)
        prices = [c.label for c in svc.children if getattr(c, "style", None) == __import__("discord").ButtonStyle.danger]
        assert prices == ["500"]
        assert "(500)" in ui.instant_embed(fake).title
        co = ui.checkout_totals({"tester_subtotal": 500, "total_payment": 500}, 0)
        assert ui.checkout_embed(fake, {"test_id": "RT-1"}, co).fields
        assert ui.CheckoutView(fake, "RT-1").children

    asyncio.run(run())
