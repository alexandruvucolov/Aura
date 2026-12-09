"""Billing / entitlement service for the monetized features (Telegram Stars)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bot.config import Settings
from bot.db.database import Database

PAYWALL_VOICE = "îmi place să-ți vorbesc, dar vocea mea e doar pentru cei cu Premium 😏 apasă pe buton"
PAYWALL_SFW = "mai multe selfie-uri? fă upgrade la Premium și îți trimit câte vrei 💕"
PAYWALL_AGE = "conținutul ăsta e doar pentru majori (18+). confirmă vârsta înainte"
PAYWALL_SUPER = "pozele astea sunt doar pentru Super Premium 🔥"
PAYWALL_NSFW_EXTRA = "ai terminat pozele speciale de azi, dragule 😏 mai poți lua câteva"


TIER_RANK = {"free": 0, "premium": 1, "super": 2}

# Where an allowed NSFW/SFW generation is "paid" from (so it can be undone).
SOURCE_OWNER = "owner"
SOURCE_DAILY = "daily"
SOURCE_CREDIT = "credit"
SOURCE_TRIAL = "trial"


@dataclass
class AccessResult:
    allowed: bool
    message: str | None = None
    use_credit: bool = False
    source: str | None = None  # SOURCE_* once reserved
    day: str | None = None  # usage day the reservation was booked on


def _parse_dt(iso_str: str | None) -> datetime | None:
    """Parse a stored ISO timestamp; naive values are treated as UTC."""
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _is_future(iso_str: str | None) -> bool:
    dt = _parse_dt(iso_str)
    return dt is not None and dt > datetime.now(timezone.utc)


class BillingService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        # Serialises check-and-reserve so two parallel requests can't both pass
        # a limit / spend the same last credit (single-process bot).
        self._lock = asyncio.Lock()

    async def is_owner(self, user_id: int) -> bool:
        return self.settings.owner_id is not None and user_id == self.settings.owner_id

    async def subscription(self, user_id: int) -> tuple[str, datetime | None]:
        """Return the *active* (tier, expiry). Expired subscriptions are 'free'."""
        row = await self.db.get_billing(user_id)
        if not row:
            return "free", None
        tier = row.get("tier") or "free"
        until = _parse_dt(row.get("premium_until"))
        if tier in ("premium", "super") and until and until > datetime.now(timezone.utc):
            return tier, until
        return "free", None

    async def tier(self, user_id: int) -> str:
        if await self.is_owner(user_id):
            return "super"
        return (await self.subscription(user_id))[0]

    async def is_premium(self, user_id: int) -> bool:
        return (await self.tier(user_id)) in ("premium", "super")

    async def is_super(self, user_id: int) -> bool:
        return (await self.tier(user_id)) == "super"

    async def is_age_verified(self, user_id: int) -> bool:
        if await self.is_owner(user_id):
            return True
        row = await self.db.get_billing(user_id)
        return bool(row and row.get("age_verified"))

    def _price(self, tier: str) -> int:
        if tier == "super":
            return self.settings.super_premium_stars
        if tier == "premium":
            return self.settings.premium_stars
        return 0

    def _convert(self, duration: timedelta, from_tier: str, to_tier: str) -> timedelta:
        """Convert time on one tier into equivalent-value time on another tier
        (pro-rated by price), e.g. 30 Premium days → 10 Super days."""
        if from_tier == to_tier:
            return duration
        src, dst = self._price(from_tier), self._price(to_tier)
        if src <= 0 or dst <= 0:
            return duration
        return duration * (src / dst)

    async def grant(self, user_id: int, tier: str, days: int) -> None:
        """Grant or renew a subscription, keeping the value of remaining time.

        * same tier (active) → extend from the current expiry
        * upgrade Premium → Super → remaining Premium time is converted to
          Super time pro-rata by price (no free Super days)
        * lower tier while a higher one is active → the purchased days are
          converted into the higher tier pro-rata (never a downgrade, and a
          cheap purchase can't extend the expensive tier 1:1)
        * expired / free → starts now on the purchased tier
        """
        if tier not in ("premium", "super") or days <= 0:
            return
        now = datetime.now(timezone.utc)
        async with self._lock:
            current_tier, current_until = await self.subscription(user_id)
            remaining = (current_until - now) if current_until else timedelta(0)
            purchased = timedelta(days=days)

            if current_tier == "free":
                new_tier, until = tier, now + purchased
            elif TIER_RANK[tier] >= TIER_RANK[current_tier]:
                new_tier = tier
                until = now + self._convert(remaining, current_tier, tier) + purchased
            else:
                new_tier = current_tier
                until = current_until + self._convert(purchased, tier, current_tier)

            await self.db.set_tier(user_id, new_tier, until.isoformat())

    async def revoke(self, user_id: int, tier: str, days: int) -> None:
        """Undo a subscription purchase (refund): remove its value from the
        current subscription; drops to free when nothing is left."""
        now = datetime.now(timezone.utc)
        async with self._lock:
            current_tier, current_until = await self.subscription(user_id)
            if current_tier == "free" or current_until is None:
                return
            until = current_until - self._convert(timedelta(days=days), tier, current_tier)
            if until <= now:
                await self.db.set_tier(user_id, "free", now.isoformat())
            else:
                await self.db.set_tier(user_id, current_tier, until.isoformat())

    async def add_credits(self, user_id: int, count: int) -> None:
        await self.db.add_nsfw_credits(user_id, count)

    async def remove_credits(self, user_id: int, count: int) -> None:
        await self.db.remove_nsfw_credits(user_id, count)

    async def mark_age_verified(self, user_id: int) -> None:
        await self.db.set_age_verified(user_id)

    def _today(self) -> str:
        return datetime.now(ZoneInfo(self.settings.timezone)).strftime("%Y-%m-%d")

    async def _used(self, user_id: int, kind: str) -> int:
        return await self.db.get_usage(user_id, kind, self._today())

    async def credits(self, user_id: int) -> int:
        row = await self.db.get_billing(user_id)
        return int(row.get("nsfw_credits") or 0) if row else 0

    @staticmethod
    def _usage_key(kind: str) -> str:
        return "nsfw_image" if kind == "nsfw" else "sfw_selfie"

    async def check(self, user_id: int, kind: str) -> AccessResult:
        """Decide (read-only) whether ``kind`` (voice/sfw/nsfw) is allowed now.

        For image generation use :meth:`reserve` / :meth:`release` instead —
        they book the slot atomically *before* the (slow, paid) generation.
        """
        if await self.is_owner(user_id):
            return AccessResult(True, source=SOURCE_OWNER)

        if kind == "voice":
            if await self.is_premium(user_id):
                return AccessResult(True)
            return AccessResult(False, PAYWALL_VOICE)

        tier = await self.tier(user_id)

        if kind == "sfw":
            if tier == "super":
                limit = self.settings.super_sfw_daily_limit
            elif tier == "premium":
                limit = self.settings.premium_sfw_daily_limit
            else:
                limit = self.settings.sfw_free_daily_limit
            if await self._used(user_id, "sfw_selfie") < limit:
                return AccessResult(True, source=SOURCE_DAILY)
            return AccessResult(False, PAYWALL_SFW)

        if kind == "nsfw":
            if not await self.is_age_verified(user_id):
                return AccessResult(False, PAYWALL_AGE)
            # Super users spend their included daily allowance first, so bought
            # credits are kept for when the allowance runs out.
            if tier == "super" and (
                await self._used(user_id, "nsfw_image") < self.settings.super_nsfw_daily_limit
            ):
                return AccessResult(True, source=SOURCE_DAILY)
            # NSFW credits work for any age-verified user (bought or referral reward).
            if await self.credits(user_id) > 0:
                return AccessResult(True, use_credit=True, source=SOURCE_CREDIT)
            if tier == "super":
                return AccessResult(False, PAYWALL_NSFW_EXTRA)
            # Free trial: a few free NSFW images for new users, then hard paywall.
            if await self.db.get_trial_nsfw_used(user_id) < self.settings.free_trial_nsfw_count:
                return AccessResult(True, source=SOURCE_TRIAL)
            return AccessResult(False, PAYWALL_SUPER)

        return AccessResult(True)

    async def reserve(self, user_id: int, kind: str) -> AccessResult:
        """Atomically check access and book the usage *before* generating.

        Call :meth:`release` with the returned result if the generation or
        delivery fails, so the user isn't charged for an image they never got.
        """
        async with self._lock:
            result = await self.check(user_id, kind)
            if not result.allowed or kind == "voice" or result.source == SOURCE_OWNER:
                return result
            result.day = self._today()
            if result.source == SOURCE_CREDIT:
                if not await self.db.consume_nsfw_credit(user_id):
                    return AccessResult(False, PAYWALL_NSFW_EXTRA)
            elif result.source == SOURCE_TRIAL:
                await self.db.increment_trial_nsfw(user_id)
            # Daily usage is always recorded (also drives /status and stats).
            await self.db.increment_usage(user_id, self._usage_key(kind), result.day)
            return result

    async def release(self, user_id: int, kind: str, result: AccessResult) -> None:
        """Undo a :meth:`reserve` (generation failed / nothing was delivered)."""
        if not result.allowed or kind == "voice" or result.source in (None, SOURCE_OWNER):
            return
        async with self._lock:
            if result.source == SOURCE_CREDIT:
                await self.db.add_nsfw_credits(user_id, 1)
            elif result.source == SOURCE_TRIAL:
                await self.db.decrement_trial_nsfw(user_id)
            await self.db.decrement_usage(
                user_id, self._usage_key(kind), result.day or self._today()
            )
        result.source = None  # make release idempotent
