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
        r1 = await billing.reserve(42, "nsfw")
        assert r1.allowed and not r1.use_credit

        r2 = await billing.reserve(42, "nsfw")
        assert r2.allowed

        r3 = await billing.reserve(42, "nsfw")
        assert not r3.allowed, "trial should be exhausted"

        # a failed generation gives the trial image back
        await billing.release(42, "nsfw", r2)
        await billing.release(42, "nsfw", r2)  # idempotent
        assert await db.get_trial_nsfw_used(42) == 1
        assert (await billing.reserve(42, "nsfw")).allowed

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


def _make_billing(db, **overrides):
    from bot.config import Settings
    from bot.services.billing import BillingService

    settings = Settings(bot_token="x", openrouter_api_key="x", owner_id=1, **overrides)
    return BillingService(db, settings), settings


def _days_left(until) -> float:
    return (until - datetime.now(timezone.utc)).total_seconds() / 86400


async def test_subscription_grants() -> None:
    from datetime import timedelta

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()
        billing, _ = _make_billing(db)  # premium 300, super 900

        # fresh purchase
        await billing.grant(10, "premium", 30)
        tier, until = await billing.subscription(10)
        assert tier == "premium" and 29.9 < _days_left(until) <= 30

        # renewal extends from current expiry
        await billing.grant(10, "premium", 30)
        assert 59.9 < _days_left((await billing.subscription(10))[1]) <= 60

        # upgrade: 60 premium days -> 20 super days (pro-rata) + 30 purchased
        await billing.grant(10, "super", 30)
        tier, until = await billing.subscription(10)
        assert tier == "super" and 49.9 < _days_left(until) <= 50, _days_left(until)

        # premium purchase while super is active -> +10 super days, no downgrade
        await billing.grant(10, "premium", 30)
        tier, until = await billing.subscription(10)
        assert tier == "super" and 59.9 < _days_left(until) <= 60, _days_left(until)

        # expired super + premium purchase -> premium (stale tier column ignored)
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        await db.set_tier(11, "super", past)
        assert await billing.tier(11) == "free"
        await billing.grant(11, "premium", 30)
        assert (await billing.subscription(11))[0] == "premium"

        # refund revokes the purchase value
        await billing.revoke(11, "premium", 30)
        assert await billing.tier(11) == "free"

        await db.close()


async def test_nsfw_allowance_order_and_credits() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()
        billing, _ = _make_billing(db, super_nsfw_daily_limit=1)

        await db.set_age_verified(20)
        await billing.grant(20, "super", 30)
        await billing.add_credits(20, 1)

        # daily allowance first, credits are kept
        r1 = await billing.reserve(20, "nsfw")
        assert r1.allowed and not r1.use_credit
        assert await billing.credits(20) == 1
        # then the credit
        r2 = await billing.reserve(20, "nsfw")
        assert r2.allowed and r2.use_credit
        assert await billing.credits(20) == 0
        # then the paywall
        assert not (await billing.reserve(20, "nsfw")).allowed
        # failure refunds the credit
        await billing.release(20, "nsfw", r2)
        assert await billing.credits(20) == 1

        # parallel reservations can't overspend one credit
        await db.set_age_verified(21)
        await billing.add_credits(21, 1)
        results = await asyncio.gather(*(billing.reserve(21, "nsfw") for _ in range(5)))
        assert sum(r.allowed for r in results) == 1, results

        # SFW (also used by regenerate): free = 1/day
        assert (await billing.reserve(22, "sfw")).allowed
        assert not (await billing.reserve(22, "sfw")).allowed

        await db.close()


class _FakeContainer:
    def __init__(self, db, billing, settings) -> None:
        self.db, self.billing, self.settings = db, billing, settings


async def test_payment_flow() -> None:
    from bot.handlers import payments

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()
        billing, settings = _make_billing(db)
        c = _FakeContainer(db, billing, settings)
        v = payments.validate_pre_checkout

        # pre-checkout validation
        assert await v(c, 30, payments.PAYLOAD_SUPER, "XTR", 900) is None
        assert await v(c, 30, payments.PAYLOAD_SUPER, "XTR", 1)  # stale price
        assert await v(c, 30, "bogus", "XTR", 900)
        assert await v(c, 30, payments.PAYLOAD_NSFW_PACK, "XTR", 400)  # not 18+
        await db.set_age_verified(30)
        assert await v(c, 30, payments.PAYLOAD_NSFW_PACK, "XTR", 400) is None

        # fulfilment is idempotent per charge id
        p = await payments.fulfil_payment(c, 30, payments.PAYLOAD_NSFW_PACK, 400, "ch_1")
        assert p is not None and await billing.credits(30) == 5
        assert await payments.fulfil_payment(c, 30, payments.PAYLOAD_NSFW_PACK, 400, "ch_1") is None
        assert await billing.credits(30) == 5

        await payments.fulfil_payment(c, 30, payments.PAYLOAD_SUPER, 900, "ch_2")
        assert await billing.tier(30) == "super"

        # refunds revoke benefits once and drop out of revenue
        assert await payments.apply_refund(c, "ch_1") is not None
        assert await payments.apply_refund(c, "ch_1") is None
        assert await billing.credits(30) == 0
        await payments.apply_refund(c, "ch_2")
        assert await billing.tier(30) == "free"
        stats = await db.get_stats("2000-01-01")
        assert stats["revenue_total"] == 0 and stats["refunds_total"] == 2

        await db.close()


async def test_stats_active_tiers_and_new_users() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()
        assert await db.ensure_user(5, "2026-11-15T10:00:00+02:00") is True
        assert await db.ensure_user(5) is False
        await db.set_tier(6, "super", "2020-01-01T00:00:00+00:00")  # expired
        s = await db.get_stats("2026-11-15")
        assert s["new_today"] == 1
        assert s["tiers"]["super"] == 0 and s["tiers"]["free"] == 2, s["tiers"]
        await db.close()


async def test_debouncer_does_not_cancel_running_reply() -> None:
    from bot.handlers import chat

    chat.DEBOUNCE_MIN = chat.DEBOUNCE_MAX = 0.01
    replies: list[list[str]] = []

    class D(chat.Debouncer):
        async def _respond(self, user_id, texts):
            await asyncio.sleep(0.1)  # a slow reply (e.g. image generation)
            replies.append(texts)

    d = D(container=None)
    await d.enqueue(1, "a")
    await asyncio.sleep(0.05)  # reply for "a" is now running
    await d.enqueue(1, "b")
    await asyncio.sleep(0.4)
    assert replies == [["a"], ["b"]], replies


async def test_intent_detection() -> None:
    from types import SimpleNamespace

    from bot.services import llm

    class Completions:
        async def create(self, **kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(
                    content="```json\n{\"voice\": true, \"selfie\": false}\n```"))]
            )

    class FakeClient:
        chat = SimpleNamespace(completions=Completions())

    llm._client = FakeClient()
    r = await llm.detect_intent("as vrea sa iti aud vocea")
    assert r == {"voice": True, "selfie": False}, r
    llm._client = None  # restore so other tests don't reuse the fake


def main() -> None:
    test_split_bubbles()
    test_persona()
    test_image_ext()
    test_selfie_consistency()
    asyncio.run(test_database_and_memory())
    asyncio.run(test_new_features())
    asyncio.run(test_billing_trial())
    asyncio.run(test_stats())
    asyncio.run(test_subscription_grants())
    asyncio.run(test_nsfw_allowance_order_and_credits())
    asyncio.run(test_payment_flow())
    asyncio.run(test_stats_active_tiers_and_new_users())
    asyncio.run(test_debouncer_does_not_cancel_running_reply())
    asyncio.run(test_intent_detection())
    print("All smoke tests passed ✔")


if __name__ == "__main__":
    main()
