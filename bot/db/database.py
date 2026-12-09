"""SQLite schema and async CRUD helpers for Aura."""

from __future__ import annotations

from datetime import datetime, timezone

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_user_id ON messages (user_id, id);

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    last_interaction TEXT,
    checkin_cooldown_until TEXT,
    messages_since_extraction INTEGER NOT NULL DEFAULT 0,
    tier TEXT NOT NULL DEFAULT 'free',
    premium_until TEXT,
    nsfw_credits INTEGER NOT NULL DEFAULT 0,
    age_verified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS usage (
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    day TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, kind, day)
);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_user_id ON facts (user_id);

CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    file_path TEXT NOT NULL,
    kind TEXT NOT NULL,
    prompt TEXT,
    context TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_images_user_id ON images (user_id);

CREATE TABLE IF NOT EXISTS referrals (
    referrer_id INTEGER NOT NULL,
    referred_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (referred_id)
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    payload TEXT NOT NULL,
    stars INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    charge_id TEXT,
    refunded INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_payments_user_id ON payments (user_id);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Async SQLite access layer holding a single :class:`aiosqlite.Connection`."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        return self._conn

    async def connect(self) -> None:
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        # WAL makes the immediate os._exit() on SIGTERM safe and lets readers
        # (e.g. sqlite3 CLI) coexist with the bot; busy_timeout avoids
        # "database is locked" errors under brief contention.
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA busy_timeout=5000")
        await self._conn.executescript(SCHEMA)
        await self._migrate()
        await self._conn.commit()

    async def _columns(self, table: str) -> set[str]:
        cursor = await self._conn.execute(f"PRAGMA table_info({table})")
        cols = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        return cols

    async def _migrate(self) -> None:
        """Add columns introduced after the first release to existing tables."""
        cols = await self._columns("users")
        for name, ddl in (
            ("tier", "TEXT NOT NULL DEFAULT 'free'"),
            ("premium_until", "TEXT"),
            ("nsfw_credits", "INTEGER NOT NULL DEFAULT 0"),
            ("age_verified", "INTEGER NOT NULL DEFAULT 0"),
            ("trial_nsfw_used", "INTEGER NOT NULL DEFAULT 0"),
            ("created_at", "TEXT"),
        ):
            if name not in cols:
                await self._conn.execute(f"ALTER TABLE users ADD COLUMN {name} {ddl}")

        # Payments: Telegram charge id (idempotency + refunds) and refund flag.
        cols = await self._columns("payments")
        for name, ddl in (
            ("charge_id", "TEXT"),
            ("refunded", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in cols:
                await self._conn.execute(f"ALTER TABLE payments ADD COLUMN {name} {ddl}")
        # NULLs are allowed multiple times in a UNIQUE index (legacy rows).
        await self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_charge_id ON payments (charge_id)"
        )

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    # ── messages ────────────────────────────────────────────────────────
    async def add_message(
        self, user_id: int, role: str, content: str, created_at: str | None = None
    ) -> None:
        await self.conn.execute(
            "INSERT INTO messages (user_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (user_id, role, content, created_at or utc_now_iso()),
        )
        await self.conn.commit()

    async def record_user_message(
        self, user_id: int, content: str, created_at: str | None = None
    ) -> None:
        """Store an inbound message and bump the fact-extraction counter."""
        ts = created_at or utc_now_iso()
        await self.add_message(user_id, "user", content, ts)
        await self.conn.execute(
            "INSERT INTO users (user_id, messages_since_extraction, created_at) VALUES (?, 1, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "messages_since_extraction = messages_since_extraction + 1",
            (user_id, ts),
        )
        await self.conn.commit()

    async def get_recent_messages(self, user_id: int, limit: int = 30) -> list[dict]:
        cursor = await self.conn.execute(
            "SELECT id, user_id, role, content, created_at FROM messages "
            "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in reversed(rows)]

    async def clear_messages(self, user_id: int) -> None:
        await self.conn.execute("DELETE FROM messages WHERE user_id = ?", (user_id,))
        await self.conn.commit()

    # ── user state ──────────────────────────────────────────────────────
    async def ensure_user(self, user_id: int, created_at: str | None = None) -> bool:
        """Create the user row if missing. Returns True if the user is new."""
        cursor = await self.conn.execute(
            "INSERT INTO users (user_id, created_at) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO NOTHING",
            (user_id, created_at or utc_now_iso()),
        )
        created = cursor.rowcount > 0
        await cursor.close()
        await self.conn.commit()
        return created

    async def get_user(self, user_id: int) -> dict | None:
        cursor = await self.conn.execute(
            "SELECT user_id, last_interaction, checkin_cooldown_until, "
            "messages_since_extraction FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = await cursor.fetchone()
        await cursor.close()
        return dict(row) if row else None

    async def set_last_interaction(self, user_id: int, timestamp: str | None = None) -> None:
        timestamp = timestamp or utc_now_iso()
        await self.conn.execute(
            "INSERT INTO users (user_id, last_interaction) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET last_interaction = excluded.last_interaction",
            (user_id, timestamp),
        )
        await self.conn.commit()

    async def set_checkin_cooldown_until(self, user_id: int, timestamp: str) -> None:
        await self.conn.execute(
            "INSERT INTO users (user_id, checkin_cooldown_until) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "checkin_cooldown_until = excluded.checkin_cooldown_until",
            (user_id, timestamp),
        )
        await self.conn.commit()

    async def reset_extraction_counter(self, user_id: int) -> None:
        await self.conn.execute(
            "UPDATE users SET messages_since_extraction = 0 WHERE user_id = ?", (user_id,)
        )
        await self.conn.commit()

    async def get_all_user_ids(self) -> list[int]:
        cursor = await self.conn.execute("SELECT user_id FROM users")
        rows = await cursor.fetchall()
        await cursor.close()
        return [row["user_id"] for row in rows]

    # ── long-term facts ─────────────────────────────────────────────────
    async def add_fact(self, user_id: int, content: str, created_at: str | None = None) -> None:
        await self.conn.execute(
            "INSERT INTO facts (user_id, content, created_at) VALUES (?, ?, ?)",
            (user_id, content, created_at or utc_now_iso()),
        )
        await self.conn.commit()

    async def get_facts(self, user_id: int) -> list[dict]:
        cursor = await self.conn.execute(
            "SELECT id, user_id, content, created_at FROM facts "
            "WHERE user_id = ? ORDER BY id DESC",
            (user_id,),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in rows]

    async def delete_fact(self, user_id: int, fact_id: int) -> None:
        await self.conn.execute(
            "DELETE FROM facts WHERE user_id = ? AND id = ?", (user_id, fact_id)
        )
        await self.conn.commit()

    # ── billing / entitlements ─────────────────────────────────────────
    async def get_billing(self, user_id: int) -> dict | None:
        cursor = await self.conn.execute(
            "SELECT user_id, tier, premium_until, nsfw_credits, age_verified "
            "FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = await cursor.fetchone()
        await cursor.close()
        return dict(row) if row else None

    async def set_tier(self, user_id: int, tier: str, premium_until: str) -> None:
        await self.conn.execute(
            "INSERT INTO users (user_id, tier, premium_until) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "tier = excluded.tier, premium_until = excluded.premium_until",
            (user_id, tier, premium_until),
        )
        await self.conn.commit()

    async def add_nsfw_credits(self, user_id: int, count: int) -> None:
        await self.conn.execute(
            "INSERT INTO users (user_id, nsfw_credits) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "nsfw_credits = nsfw_credits + excluded.nsfw_credits",
            (user_id, count),
        )
        await self.conn.commit()

    async def consume_nsfw_credit(self, user_id: int) -> bool:
        """Atomically take one credit. Returns False if the user had none left."""
        cursor = await self.conn.execute(
            "UPDATE users SET nsfw_credits = nsfw_credits - 1 "
            "WHERE user_id = ? AND nsfw_credits > 0",
            (user_id,),
        )
        consumed = cursor.rowcount > 0
        await cursor.close()
        await self.conn.commit()
        return consumed

    async def remove_nsfw_credits(self, user_id: int, count: int) -> None:
        """Take back credits (e.g. after a refund), never going below zero."""
        await self.conn.execute(
            "UPDATE users SET nsfw_credits = MAX(0, nsfw_credits - ?) WHERE user_id = ?",
            (count, user_id),
        )
        await self.conn.commit()

    async def set_age_verified(self, user_id: int) -> None:
        await self.conn.execute(
            "INSERT INTO users (user_id, age_verified) VALUES (?, 1) "
            "ON CONFLICT(user_id) DO UPDATE SET age_verified = 1",
            (user_id,),
        )
        await self.conn.commit()

    async def get_usage(self, user_id: int, kind: str, day: str) -> int:
        cursor = await self.conn.execute(
            "SELECT count FROM usage WHERE user_id = ? AND kind = ? AND day = ?",
            (user_id, kind, day),
        )
        row = await cursor.fetchone()
        await cursor.close()
        return int(row["count"]) if row else 0

    async def increment_usage(self, user_id: int, kind: str, day: str) -> None:
        await self.conn.execute(
            "INSERT INTO usage (user_id, kind, day, count) VALUES (?, ?, ?, 1) "
            "ON CONFLICT(user_id, kind, day) DO UPDATE SET count = count + 1",
            (user_id, kind, day),
        )
        await self.conn.commit()

    async def decrement_usage(self, user_id: int, kind: str, day: str) -> None:
        """Undo one usage (generation failed after the slot was reserved)."""
        await self.conn.execute(
            "UPDATE usage SET count = MAX(0, count - 1) "
            "WHERE user_id = ? AND kind = ? AND day = ?",
            (user_id, kind, day),
        )
        await self.conn.commit()

    # ── generated images ───────────────────────────────────────────────
    async def add_image(
        self,
        user_id: int,
        file_path: str,
        kind: str,
        prompt: str | None = None,
        context: str | None = None,
        created_at: str | None = None,
    ) -> int:
        cursor = await self.conn.execute(
            "INSERT INTO images (user_id, file_path, kind, prompt, context, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, file_path, kind, prompt, context, created_at or utc_now_iso()),
        )
        await self.conn.commit()
        return int(cursor.lastrowid)

    async def get_images(self, user_id: int, limit: int = 20) -> list[dict]:
        cursor = await self.conn.execute(
            "SELECT id, user_id, file_path, kind, prompt, context, created_at "
            "FROM images WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in rows]

    async def get_image(self, image_id: int) -> dict | None:
        cursor = await self.conn.execute(
            "SELECT id, user_id, file_path, kind, prompt, context, created_at "
            "FROM images WHERE id = ?",
            (image_id,),
        )
        row = await cursor.fetchone()
        await cursor.close()
        return dict(row) if row else None

    async def count_images(self, user_id: int) -> int:
        cursor = await self.conn.execute(
            "SELECT COUNT(*) AS n FROM images WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        return int(row["n"]) if row else 0

    # ── referrals ──────────────────────────────────────────────────────
    async def add_referral(self, referrer_id: int, referred_id: int) -> bool:
        """Record a referral. Returns False if this user was already referred."""
        try:
            await self.conn.execute(
                "INSERT INTO referrals (referrer_id, referred_id, created_at) VALUES (?, ?, ?)",
                (referrer_id, referred_id, utc_now_iso()),
            )
            await self.conn.commit()
            return True
        except Exception:
            return False  # duplicate (already referred) or DB error

    async def get_referral_count(self, referrer_id: int) -> int:
        cursor = await self.conn.execute(
            "SELECT COUNT(*) AS n FROM referrals WHERE referrer_id = ?", (referrer_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        return int(row["n"]) if row else 0

    async def get_referrer(self, referred_id: int) -> int | None:
        cursor = await self.conn.execute(
            "SELECT referrer_id FROM referrals WHERE referred_id = ?", (referred_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        return int(row["referrer_id"]) if row else None

    # ── free trial (NSFW) ──────────────────────────────────────────────
    async def get_trial_nsfw_used(self, user_id: int) -> int:
        cursor = await self.conn.execute(
            "SELECT trial_nsfw_used FROM users WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        return int(row["trial_nsfw_used"]) if row else 0

    async def increment_trial_nsfw(self, user_id: int) -> None:
        await self.conn.execute(
            "INSERT INTO users (user_id, trial_nsfw_used) VALUES (?, 1) "
            "ON CONFLICT(user_id) DO UPDATE SET trial_nsfw_used = trial_nsfw_used + 1",
            (user_id,),
        )
        await self.conn.commit()

    async def decrement_trial_nsfw(self, user_id: int) -> None:
        await self.conn.execute(
            "UPDATE users SET trial_nsfw_used = MAX(0, trial_nsfw_used - 1) WHERE user_id = ?",
            (user_id,),
        )
        await self.conn.commit()

    # ── payments / revenue ──────────────────────────────────────────────
    async def record_payment(
        self,
        user_id: int,
        payload: str,
        stars: int,
        created_at: str | None = None,
        charge_id: str | None = None,
    ) -> bool:
        """Store a payment. Returns False if ``charge_id`` was already recorded
        (Telegram re-delivered the same successful_payment update)."""
        cursor = await self.conn.execute(
            "INSERT INTO payments (user_id, payload, stars, created_at, charge_id) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(charge_id) DO NOTHING",
            (user_id, payload, stars, created_at or utc_now_iso(), charge_id),
        )
        inserted = cursor.rowcount > 0
        await cursor.close()
        await self.conn.commit()
        return inserted

    async def get_payment(self, charge_id: str) -> dict | None:
        cursor = await self.conn.execute(
            "SELECT id, user_id, payload, stars, created_at, charge_id, refunded "
            "FROM payments WHERE charge_id = ?",
            (charge_id,),
        )
        row = await cursor.fetchone()
        await cursor.close()
        return dict(row) if row else None

    async def mark_payment_refunded(self, charge_id: str) -> bool:
        """Flag a payment as refunded. Returns False if unknown or already refunded."""
        cursor = await self.conn.execute(
            "UPDATE payments SET refunded = 1 WHERE charge_id = ? AND refunded = 0",
            (charge_id,),
        )
        changed = cursor.rowcount > 0
        await cursor.close()
        await self.conn.commit()
        return changed

    async def get_payments(self, user_id: int, limit: int = 10) -> list[dict]:
        cursor = await self.conn.execute(
            "SELECT id, user_id, payload, stars, created_at, charge_id, refunded "
            "FROM payments WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in rows]

    # ── stats (owner dashboard / daily summary) ─────────────────────────
    async def get_stats(self, day: str) -> dict:
        """Aggregate metrics. ``day`` is 'YYYY-MM-DD' in the bot's timezone."""

        async def scalar(sql: str, params: tuple = ()) -> int:
            cursor = await self.conn.execute(sql, params)
            row = await cursor.fetchone()
            await cursor.close()
            return int(row[0]) if row and row[0] is not None else 0

        return {
            "total_users": await scalar("SELECT COUNT(*) FROM users"),
            "new_today": await scalar("SELECT COUNT(*) FROM users WHERE created_at LIKE ?", (day + "%",)),
            "active_today": await scalar("SELECT COUNT(*) FROM users WHERE last_interaction LIKE ?", (day + "%",)),
            "age_verified": await scalar("SELECT COUNT(*) FROM users WHERE age_verified = 1"),
            "referrals": await scalar("SELECT COUNT(*) FROM referrals"),
            "credits_outstanding": await scalar("SELECT COALESCE(SUM(nsfw_credits), 0) FROM users"),
            # Only *active* subscriptions — the tier column is never reset on
            # expiry, so filter on premium_until (SQLite normalises the offset).
            "tiers": {
                "free": await scalar(
                    "SELECT COUNT(*) FROM users WHERE tier NOT IN ('premium', 'super') "
                    "OR premium_until IS NULL OR datetime(premium_until) <= datetime('now')"
                ),
                "premium": await scalar(
                    "SELECT COUNT(*) FROM users WHERE tier = 'premium' "
                    "AND datetime(premium_until) > datetime('now')"
                ),
                "super": await scalar(
                    "SELECT COUNT(*) FROM users WHERE tier = 'super' "
                    "AND datetime(premium_until) > datetime('now')"
                ),
            },
            "images_total": await scalar("SELECT COUNT(*) FROM images"),
            "images_today": await scalar("SELECT COUNT(*) FROM images WHERE created_at LIKE ?", (day + "%",)),
            "images_by_kind": {
                kind: await scalar("SELECT COUNT(*) FROM images WHERE kind = ?", (kind,))
                for kind in ("sfw", "nsfw", "undress")
            },
            "revenue_total": await scalar("SELECT COALESCE(SUM(stars), 0) FROM payments WHERE refunded = 0"),
            "revenue_today": await scalar(
                "SELECT COALESCE(SUM(stars), 0) FROM payments WHERE refunded = 0 AND created_at LIKE ?",
                (day + "%",),
            ),
            "payments_today": await scalar(
                "SELECT COUNT(*) FROM payments WHERE refunded = 0 AND created_at LIKE ?", (day + "%",)
            ),
            "refunds_total": await scalar("SELECT COUNT(*) FROM payments WHERE refunded = 1"),
        }
