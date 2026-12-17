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

    sfw = build_selfie_prompt("hei")
    assert "slim toned figure" in sfw  # consistent body type
    assert "gold necklace" in sfw  # consistent accessory
    assert "wearing" in sfw  # SFW has a fixed wardrobe


async def test_new_features() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(os.path.join(tmp, "test.db"))
        await db.connect()

        # generated images
        img_id = await db.add_image(42, "42/abc.png", "sfw", "prompt", "context")
        assert img_id > 0
        imgs = await db.get_images(42)
        assert len(imgs) == 1 and imgs[0]["kind"] == "sfw"
        one = await db.get_image(img_id)
        assert one and one["prompt"] == "prompt"
        assert await db.count_images(42) == 1

        # referrals
        assert await db.add_referral(10, 42) is True
        assert await db.add_referral(10, 42) is False  # duplicate referred_id
        assert await db.get_referral_count(10) == 1
        assert await db.get_referrer(42) == 10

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
        await db.add_image(1, "1/a.png", "sfw")

        s = await db.get_stats("2026-11-15")
        assert s["total_users"] == 2
        assert s["tiers"]["super"] == 1
        assert s["revenue_total"] == 1200
        assert s["images_total"] == 1
        assert s["images_by_kind"]["sfw"] == 1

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

        # fulfilment is idempotent per charge id
        p = await payments.fulfil_payment(c, 30, payments.PAYLOAD_PREMIUM, 300, "ch_1")
        assert p is not None
        assert await payments.fulfil_payment(c, 30, payments.PAYLOAD_PREMIUM, 300, "ch_1") is None
        assert await billing.tier(30) == "premium"

        await payments.fulfil_payment(c, 30, payments.PAYLOAD_SUPER, 900, "ch_2")
        assert await billing.tier(30) == "super"

        # refunds revoke benefits once and drop out of revenue
        assert await payments.apply_refund(c, "ch_1") is not None
        assert await payments.apply_refund(c, "ch_1") is None
        assert await billing.tier(30) == "super"  # premium refunded, super remains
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


async def test_sticky_language() -> None:
    calls: list[str] = []
    answer: list[str | None] = ["en"]

    async def fake_classify(text, *, model=None):
        calls.append(text)
        return answer[0]

    original = llm._classify_language
    llm._classify_language = fake_classify
    try:
        # Short filler keeps the stored language without calling the classifier.
        assert await llm.resolve_language("ok", "ru") == "ru"
        assert await llm.resolve_language("haha", "ro") == "ro"
        assert calls == []
        # Script signals always win.
        assert await llm.resolve_language("привет", "ro") == "ru"
        assert await llm.resolve_language("mulțumesc", "en") == "ro"
        # A full sentence can switch the language; a new user is classified.
        assert await llm.resolve_language("what are you doing tonight", "ro") == "en"
        assert await llm.resolve_language("hello", None) == "en"
        # No text (photo without caption) or a failed detection keeps what we had.
        assert await llm.resolve_language("", "ru") == "ru"
        assert await llm.resolve_language("", None, "ro") == "ro"
        answer[0] = None
        assert await llm.resolve_language("what are you doing tonight", "ru") == "ru"
    finally:
        llm._classify_language = original


def _fake_vector(text: str) -> list[float]:
    lowered = text.lower()
    if "dog" in lowered or "caine" in lowered:
        return [1.0, 0.0, 0.0, 0.0]
    if "engineer" in lowered:
        return [0.0, 1.0, 0.0, 0.0]
    if "hiking" in lowered:
        return [0.0, 0.0, 1.0, 0.0]
    if "guitar" in lowered:
        return [0.0, 0.0, 0.0, 1.0]
    return [0.0, 0.0, 0.0, 0.0]


async def test_semantic_memory() -> None:
    embed_ok = [True]

    async def fake_embed(texts):
        return [_fake_vector(text) for text in texts] if embed_ok[0] else None

    async def fake_extract(history, *, model=None):
        return ["User owns a dog called Max", "User plays the guitar"]

    original_embed, original_extract = llm.embed, llm.extract_facts
    llm.embed, llm.extract_facts = fake_embed, fake_extract
    try:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(os.path.join(tmp, "test.db"))
            await db.connect()
            await db.add_fact(42, "User has a dog named Max")  # no embedding yet
            await db.add_fact(42, "User works as a backend engineer")
            await db.add_fact(42, "User likes hiking")
            memory = MemoryService(db)

            # A Romanian message shares no words with the English fact, yet finds it.
            query = "ce mai face cainele tau?"
            assert await memory.retrieve_relevant_facts(42, query, top_k=1) == [
                "User has a dog named Max"
            ]
            assert all(fact["embedding"] for fact in await db.get_facts(42))  # backfilled

            # Embedding API down → keyword fallback still returns facts.
            embed_ok[0] = False
            assert len(await memory.retrieve_relevant_facts(42, query, top_k=1)) == 1
            embed_ok[0] = True

            # A reworded duplicate is skipped; a genuinely new fact is stored.
            await db.record_user_message(42, "hi")
            await db.add_message(42, "assistant", "hey")
            await memory._extract_and_store(42)
            contents = [fact["content"] for fact in await db.get_facts(42)]
            assert "User plays the guitar" in contents and len(contents) == 4, contents

            # Deleting: only your own facts, and only once.
            fact_id = (await db.get_facts(42))[0]["id"]
            assert await db.delete_fact(7, fact_id) is False
            assert await db.delete_fact(42, fact_id) is True
            assert await db.delete_fact(42, fact_id) is False
            await db.clear_facts(42)
            assert await db.get_facts(42) == []

            # The chat language is remembered per user.
            await db.set_language(42, "ru")
            assert (await db.get_user(42))["language"] == "ru"
            await db.close()
    finally:
        llm.embed, llm.extract_facts = original_embed, original_extract


def test_incoming() -> None:
    from bot.handlers.chat import Incoming

    photo = Incoming("[Photo: a cat on a sofa]\nlook at him", user_text="look at him")
    assert photo == "[Photo: a cat on a sofa]\nlook at him"
    assert photo.user_text == "look at him" and photo.via_voice is False
    spoken = Incoming("hello there", via_voice=True)
    assert spoken.user_text == "hello there" and spoken.via_voice is True


def main() -> None:
    test_split_bubbles()
    test_persona()
    test_image_ext()
    test_selfie_consistency()
    asyncio.run(test_database_and_memory())
    asyncio.run(test_new_features())
    asyncio.run(test_stats())
    asyncio.run(test_subscription_grants())
    asyncio.run(test_payment_flow())
    asyncio.run(test_stats_active_tiers_and_new_users())
    asyncio.run(test_debouncer_does_not_cancel_running_reply())
    asyncio.run(test_intent_detection())
    asyncio.run(test_sticky_language())
    asyncio.run(test_semantic_memory())
    test_incoming()
    print("All smoke tests passed ✔")


if __name__ == "__main__":
    main()
