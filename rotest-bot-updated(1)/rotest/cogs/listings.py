"""Background loop: move upcoming tests to active, mark ended, retry role grants."""

from __future__ import annotations

import logging
import os
import time

import discord
from discord.ext import commands, tasks

from rotest.bot import RoTestBot
from rotest.cogs.manage import try_grant_active_tester
from rotest.listings import refresh_test_messages

log = logging.getLogger(__name__)


class ListingsCog(commands.Cog):
    def __init__(self, bot: RoTestBot):
        self.bot = bot
        self._migrated: set[str] = set()

    async def cog_load(self) -> None:
        if self.bot.testing or os.environ.get("ROTEST_TESTING"):
            return
        self.tick.change_interval(seconds=max(10, int(self.bot.cfg.listing_loop_seconds)))
        self.tick.start()

    async def cog_unload(self) -> None:
        if self.tick.is_running():
            self.tick.cancel()

    @tasks.loop(seconds=30)
    async def tick(self) -> None:
        now = int(time.time())
        try:
            upcoming = await self.bot.db.list_tests(statuses=["upcoming"])
            for test in upcoming:
                if test.get("start_unix") and int(test["start_unix"]) <= now:
                    updated = await self.bot.db.update_test(test["test_id"], status="active")
                    if updated:
                        await refresh_test_messages(self.bot, updated)
                        log.info("Test %s moved from upcoming to active", test["test_id"])
            active = await self.bot.db.list_tests(statuses=["active"])
            for test in active:
                end = test.get("end_unix")
                if test["test_type"] == "volunteer":
                    end = test.get("lock_unix") or (int(test.get("start_unix") or now) + self.bot.cfg.volunteer_lock_hours * 3600)
                if end and int(end) <= now:
                    updated = await self.bot.db.update_test(test["test_id"], status="ended", end_unix=int(end))
                    if updated:
                        await refresh_test_messages(self.bot, updated)
                        log.info("Test %s reached its deadline and is awaiting completion", test["test_id"])
            from rotest.discussion import summary_deadline
            from rotest.listings import announcement_channel_id

            for test in await self.bot.db.list_tests(statuses=["upcoming", "active", "ended"]):
                test_id = test["test_id"]
                closed = await self.bot.db.get_kv(f"discussion-closed:{test_id}")
                needs_close = (test["status"] == "ended" and now >= summary_deadline(test)
                               and not closed and announcement_channel_id(self.bot, test))
                has_discussion = await self.bot.db.get_kv(f"discussion:{test_id}")
                if test_id not in self._migrated or needs_close or (not has_discussion and announcement_channel_id(self.bot, test)):
                    await refresh_test_messages(self.bot, test)
                    self._migrated.add(test_id)
            pending = await self.bot.db.users_with_pending_role_grant()
            if pending and self.bot.cfg.guild_id:
                guild = self.bot.get_guild(self.bot.cfg.guild_id)
                if guild:
                    for user in pending:
                        await try_grant_active_tester(self.bot, guild, int(user["user_id"]))
        except Exception:
            log.exception("Listing loop failed")

    @tick.before_loop
    async def before_tick(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: RoTestBot) -> None:
    await bot.add_cog(ListingsCog(bot))
