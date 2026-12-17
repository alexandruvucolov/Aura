"""Two-tier memory: short-term sliding window + long-term fact store.

Long-term memory uses SQLite + lightweight token-overlap scoring so the bot
works out of the box with no extra infrastructure. The retrieval function is
isolated in :meth:`MemoryService.retrieve_relevant_facts` so it can later be
swapped for `chromadb` / `mem0ai` embeddings without touching call sites.
"""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timezone

from bot.config import get_settings
from bot.services import llm

logger = logging.getLogger(__name__)

FACT_EXTRACTION_EVERY = 10
SHORT_TERM_WINDOW = 30
EXTRACTION_CONTEXT = 20


# Very short messages ("ok", "haha") embed as noise — they score about as high
# against every fact as a real match does — so they are not ranked by meaning.
MIN_QUERY_CHARS = 12
# Facts saved before embeddings existed are embedded lazily, this many per reply.
BACKFILL_BATCH = 200


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0


def _score_fact(fact: str, query: str) -> float:
    """Score a fact by the share of query tokens it covers (Jaccard-ish)."""
    fact_tokens = {token for token in fact.lower().split() if token.isalnum()}
    query_tokens = {token for token in query.lower().split() if token.isalnum()}
    if not query_tokens:
        return 0.0
    return len(fact_tokens & query_tokens) / len(query_tokens)


class MemoryService:
    def __init__(self, db) -> None:
        self.db = db
        self._extraction_lock = asyncio.Lock()
        # Keep strong refs so fire-and-forget tasks aren't garbage-collected.
        self._tasks: set[asyncio.Task] = set()

    async def get_context_messages(
        self, user_id: int, limit: int = SHORT_TERM_WINDOW
    ) -> list[dict]:
        rows = await self.db.get_recent_messages(user_id, limit)
        return [{"role": row["role"], "content": row["content"]} for row in rows]

    async def get_elapsed_since_last(self, user_id: int, now: datetime) -> float | None:
        """Seconds since the user's previous interaction (None on first contact)."""
        user = await self.db.get_user(user_id)
        if not user or not user["last_interaction"]:
            return None
        last = datetime.fromisoformat(user["last_interaction"])
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return (now - last).total_seconds()

    async def retrieve_relevant_facts(
        self, user_id: int, query: str, top_k: int = 5
    ) -> list[str]:
        """Return the ``top_k`` facts most relevant to ``query``.

        Facts are ranked by meaning (embeddings), so a Romanian or Russian
        message still finds a fact stored in English. With only a handful of
        facts, a very short message, or the embedding API down, it falls back
        to keyword overlap with the newest facts first.
        """
        facts = await self.db.get_facts(user_id)  # newest first
        if not facts:
            return []
        settings = get_settings()
        if (
            settings.memory_embeddings
            and len(facts) > top_k
            and len(query.strip()) >= MIN_QUERY_CHARS
        ):
            ranked = await self._rank_by_meaning(facts, query)
            if ranked is not None:
                return [fact["content"] for fact in ranked[:top_k]]
        # sorted() is stable, so ties keep the newest-first order.
        ranked = sorted(facts, key=lambda fact: _score_fact(fact["content"], query), reverse=True)
        return [fact["content"] for fact in ranked[:top_k]]

    async def _rank_by_meaning(self, facts: list[dict], query: str) -> list[dict] | None:
        """Sort facts by embedding similarity to ``query`` (``None`` if unavailable)."""
        missing = [fact for fact in facts if not fact.get("embedding")][:BACKFILL_BATCH]
        vectors = await llm.embed([query] + [fact["content"] for fact in missing])
        if not vectors:
            return None
        query_vector = vectors[0]
        for fact, vector in zip(missing, vectors[1:]):
            fact["embedding"] = vector
            await self.db.set_fact_embedding(fact["id"], vector)

        def similarity(fact: dict) -> float:
            vector = fact.get("embedding")
            return _cosine(query_vector, vector) if vector else -1.0

        return sorted(facts, key=similarity, reverse=True)

    async def maybe_extract_facts(self, user_id: int) -> None:
        """Kick off background fact extraction once enough messages accumulate."""
        user = await self.db.get_user(user_id)
        if not user or user["messages_since_extraction"] < FACT_EXTRACTION_EVERY:
            return
        async with self._extraction_lock:
            user = await self.db.get_user(user_id)
            if not user or user["messages_since_extraction"] < FACT_EXTRACTION_EVERY:
                return
            await self.db.reset_extraction_counter(user_id)
        # Fire-and-forget the network call so it never blocks the reply path.
        task = asyncio.create_task(self._extract_and_store(user_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _extract_and_store(self, user_id: int) -> None:
        try:
            history = await self.get_context_messages(user_id, limit=EXTRACTION_CONTEXT)
            if len(history) < 2:
                return
            facts = await llm.extract_facts(history)
            existing = await self.db.get_facts(user_id)
            known_text = {fact["content"].strip().lower() for fact in existing}
            fresh: list[str] = []
            for fact in facts:
                key = fact.strip().lower()
                if key and key not in known_text:
                    known_text.add(key)
                    fresh.append(fact.strip())
            if not fresh:
                return

            settings = get_settings()
            vectors = await llm.embed(fresh) if settings.memory_embeddings else None
            known_vectors = [fact["embedding"] for fact in existing if fact.get("embedding")]
            added = 0
            for index, fact in enumerate(fresh):
                vector = vectors[index] if vectors else None
                # Same fact, different wording ("has a dog named Max" / "owns a dog
                # called Max") — don't store it twice.
                if vector is not None and any(
                    _cosine(vector, known) >= settings.fact_duplicate_similarity
                    for known in known_vectors
                ):
                    continue
                await self.db.add_fact(user_id, fact, embedding=vector)
                if vector is not None:
                    known_vectors.append(vector)
                added += 1
            if added:
                logger.info("Stored %d new fact(s) for user %s", added, user_id)
        except Exception:  # best-effort background task
            logger.exception("Fact extraction failed for user %s", user_id)
