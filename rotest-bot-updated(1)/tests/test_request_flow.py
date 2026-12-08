import asyncio
from types import SimpleNamespace

from rotest.config import BotConfig
from rotest.discussion import AnnouncementView, summary_deadline
from rotest.util import test_embed as build_test_embed
from rotest.wizard import GameModal, RequestDraft, WizardView, planned_steps


def test_volunteer_form_and_scheduled_slot_pages():
    async def run():
        bot = SimpleNamespace(cfg=BotConfig())
        draft = RequestDraft(1, "Developer")
        first = WizardView(bot, draft)
        assert [opt.value for opt in first.children[0].options] == ["volunteer", "paid", "vip"]
        assert [str(opt.emoji) for opt in first.children[0].options[:2]] == ["🎯", "🤑"]
        draft.test_type = "volunteer"
        assert "duration" not in planned_steps(bot, draft)
        assert [item.label for item in GameModal(bot, draft).children] == [
            "Game name", "Game link", "Looking for",
        ]
        draft.instant = False
        draft.step = "start"
        draft.timezone = "Asia/Kolkata"
        page_one = WizardView(bot, draft).children
        assert "Next" in [getattr(item, "label", None) for item in page_one]
        slots = [int(opt.value) for opt in page_one[0].options]
        assert all(later - earlier == 1800 for earlier, later in zip(slots, slots[1:]))
        draft.slot_page += 1
        assert int(WizardView(bot, draft).children[0].options[0].value) > slots[-1]
        draft.step = "schedule_type"
        assert all(getattr(item, "label", None) != "Next" for item in WizardView(bot, draft).children)

    asyncio.run(run())


def test_announcement_links_and_embeds():
    async def run():
        bot = SimpleNamespace(cfg=BotConfig(group_url="https://www.roblox.com/communities/123"))
        test = {
            "test_id": "RT-0001", "test_type": "paid", "status": "active",
            "game_name": "My Game", "game_link": "https://www.roblox.com/games/123",
            "host_id": 1, "end_unix": 10000,
        }
        assert summary_deadline(test) == 13600
        thread = SimpleNamespace(jump_url="https://discord.com/channels/1/2")
        assert [item.label for item in AnnouncementView(bot, test, thread).children] == [
            "Play Game", "Roblox Group", "Discussion", "Submit Tester Report",
        ]
        test["status"] = "upcoming"
        assert [field.name for field in build_test_embed(test, kind="listing").fields] == ["Starts", "Platforms"]
        test["test_type"] = "volunteer"
        fields = {field.name for field in build_test_embed(test, kind="announce").fields}
        assert fields == {"Looking For", "Platforms", "Developer"}
        assert summary_deadline(test) == 10000

    asyncio.run(run())
