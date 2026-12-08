"""Offline smoke test — exercises core logic without a live bot or network.

Run with:  python tests/smoke_test.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Configure required settings before importing anything that reads them.
os.environ.setdefault("BOT_TOKEN", "123:TEST")
os.environ.setdefault("OPENROUTER_API_KEY", "sk-test")

from bot.db.database import Database  # noqa: E402
from bot.persona import build_checkin_prompt, build_system_prompt  # noqa: E402
from bot.services import llm  # noqa: E402
from bot.services.memory import MemoryService  # noqa: E402


def test_split_bubbles() -> None:
    bubbles = llm.split_bubbles("hey how are you ||| missed you |||")
    assert bubbles == ["hey how are you", "missed you"], bubbles
    # No delimiter → single bubble.
    assert llm.split_bubbles("just one line") == ["just one line"]


def test_persona() -> None:
    now = datetime(2026, 11, 15, 3, 0, tzinfo=timezone.utc)
    prompt = build_system_prompt(
        now=now,
        elapsed_since_last=3 * 24 * 3600,
        facts=["User has a dog named Max"],
    )
    assert "Aura" in prompt
    assert "Max" in prompt
    assert "|||" in prompt
    assert "română" in prompt  # speaks Romanian
    assert "Prietenul tău" in prompt  # humanized gap (Romanian)

    checkin = build_checkin_prompt(now=now, facts=["User has a dog named Max"])
    assert "Aura" in checkin
    assert "Max" in checkin


async def test_database_and_memory() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()

        await db.record_user_message(42, "hi", "2026-11-15T00:00:00+00:00")
        await db.add_message(42, "assistant", "hey!")
        rows = await db.get_recent_messages(42)
        assert len(rows) == 2, rows
        assert rows[0]["role"] == "user"

        await db.set_last_interaction(42, "2026-11-15T00:00:00+00:00")
        user = await db.get_user(42)
        assert user is not None
        assert user["messages_since_extraction"] == 1

        await db.add_fact(42, "User has a dog named Max")
        await db.add_fact(42, "User works as a backend engineer")

        memory = MemoryService(db)
        facts = await memory.retrieve_relevant_facts(42, "how is your dog Max doing")
        assert facts, "expected at least one relevant fact"
        assert "Max" in facts[0]

        later = datetime(2026, 11, 16, 0, 0, tzinfo=timezone.utc)
        elapsed = await memory.get_elapsed_since_last(42, later)
        assert elapsed == 24 * 3600, elapsed

        await db.close()


def test_image_ext() -> None:
    from bot.services import images

    assert images._ext(b"\xff\xd8\xffxxxx") == ".jpg"
    assert images._ext(b"\x89PNG\r\n\x1a\nxxxx") == ".png"


def test_selfie_consistency() -> None:
    from bot.persona import build_selfie_prompt

    sfw = build_selfie_prompt("hei", nsfw=False)
    nsfw = build_selfie_prompt("goala", nsfw=True)
    for prompt in (sfw, nsfw):
        assert "slim toned figure" in prompt  # consistent body type
        assert "gold necklace" in prompt  # consistent accessory
    assert "wearing" in sfw  # SFW has a fixed wardrobe


async def test_new_features() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()

        # generated images
        img_id = await db.add_image(42, "42/abc.png", "nsfw", "prompt", "context")
        assert img_id > 0
        imgs = await db.get_images(42)
        assert len(imgs) == 1 and imgs[0]["kind"] == "nsfw"
        one = await db.get_image(img_id)
        assert one and one["prompt"] == "prompt"
        assert await db.count_images(42) == 1

        # referrals
        assert await db.add_referral(10, 42) is True
        assert await db.add_referral(10, 42) is False  # duplicate referred_id
        assert await db.get_referral_count(10) == 1
        assert await db.get_referrer(42) == 10

        # free trial counter
        assert await db.get_trial_nsfw_used(42) == 0
        await db.increment_trial_nsfw(42)
        await db.increment_trial_nsfw(42)
        assert await db.get_trial_nsfw_used(42) == 2

        await db.close()


async def test_billing_trial() -> None:
    from bot.config import Settings
    from bot.services.billing import BillingService

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()
        settings = Settings(
            bot_token="x", openrouter_api_key="x", free_trial_nsfw_count=2, owner_id=1
        )
        billing = BillingService(db, settings)

        # new age-verified user: 2 free trial NSFW images, then hard paywall
        await db.set_age_verified(42)
        r1 = await billing.check(42, "nsfw")
        assert r1.allowed and not r1.use_credit
        await billing.commit(42, "nsfw", r1)

        r2 = await billing.check(42, "nsfw")
        assert r2.allowed
        await billing.commit(42, "nsfw", r2)

        r3 = await billing.check(42, "nsfw")
        assert not r3.allowed, "trial should be exhausted"

        # age gate still blocks unverified users
        assert not (await billing.check(43, "nsfw")).allowed

        await db.close()


async def test_stats() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()

        await db.record_user_message(1, "hi")
        await db.record_user_message(2, "hi")
        await db.set_tier(2, "super", "2027-01-01T00:00:00+00:00")
        await db.record_payment(1, "premium_30", 300)
        await db.record_payment(1, "super_30", 900)
        await db.add_image(1, "1/a.png", "nsfw")

        s = await db.get_stats("2026-11-15")
        assert s["total_users"] == 2
        assert s["tiers"]["super"] == 1
        assert s["revenue_total"] == 1200
        assert s["images_total"] == 1
        assert s["images_by_kind"]["nsfw"] == 1

        await db.close()


def main() -> None:
    test_split_bubbles()
    test_persona()
    test_image_ext()
    test_selfie_consistency()
    asyncio.run(test_database_and_memory())
    asyncio.run(test_new_features())
    asyncio.run(test_billing_trial())
    asyncio.run(test_stats())
    print("All smoke tests passed ✔")


if __name__ == "__main__":
    main()
