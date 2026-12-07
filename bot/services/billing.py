"""Billing / entitlement service for the monetized features (Telegram Stars)."""

from __future__ import annotations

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


@dataclass
class AccessResult:
    allowed: bool
    message: str | None = None
    use_credit: bool = False


def _is_future(iso_str: str) -> bool:
    try:
        return datetime.fromisoformat(iso_str) > datetime.now(timezone.utc)
    except (ValueError, TypeError):
        return False


class BillingService:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    async def is_owner(self, user_id: int) -> bool:
        return self.settings.owner_id is not None and user_id == self.settings.owner_id

    async def tier(self, user_id: int) -> str:
        if await self.is_owner(user_id):
            return "super"
        row = await self.db.get_billing(user_id)
        if not row:
            return "free"
        if row.get("tier") in ("premium", "super") and _is_future(row.get("premium_until") or ""):
            return row["tier"]
        return "free"

    async def is_premium(self, user_id: int) -> bool:
        return (await self.tier(user_id)) in ("premium", "super")

    async def is_super(self, user_id: int) -> bool:
        return (await self.tier(user_id)) == "super"

    async def is_age_verified(self, user_id: int) -> bool:
        if await self.is_owner(user_id):
            return True
        row = await self.db.get_billing(user_id)
        return bool(row and row.get("age_verified"))

    async def grant(self, user_id: int, tier: str, days: int) -> None:
        """Grant or renew a subscription without downgrading or losing remaining days."""
        now = datetime.now(timezone.utc)
        tier_rank = {"free": 0, "premium": 1, "super": 2}
        row = await self.db.get_billing(user_id)
        current_tier = (row.get("tier") if row else "free") or "free"
        current_until = row.get("premium_until") if row else None

        # Never downgrade (e.g. a Super user buying "Premium" stays Super).
        if tier_rank.get(tier, 0) < tier_rank.get(current_tier, 0):
            tier = current_tier

        # Renewals extend from the still-active expiry instead of resetting it.
        base = now
        if current_tier in ("premium", "super") and current_until and _is_future(current_until):
            try:
                base = datetime.fromisoformat(current_until)
            except (ValueError, TypeError):
                base = now

        until = (base + timedelta(days=days)).isoformat()
        await self.db.set_tier(user_id, tier, until)

    async def add_credits(self, user_id: int, count: int) -> None:
        await self.db.add_nsfw_credits(user_id, count)

    async def mark_age_verified(self, user_id: int) -> None:
        await self.db.set_age_verified(user_id)

    def _today(self) -> str:
        return datetime.now(ZoneInfo(self.settings.timezone)).strftime("%Y-%m-%d")

    async def _used(self, user_id: int, kind: str) -> int:
        return await self.db.get_usage(user_id, kind, self._today())

    async def credits(self, user_id: int) -> int:
        row = await self.db.get_billing(user_id)
        return int(row.get("nsfw_credits") or 0) if row else 0

    async def check(self, user_id: int, kind: str) -> AccessResult:
        """Decide whether ``kind`` (voice/sfw/nsfw) is allowed right now."""
        if await self.is_owner(user_id):
            return AccessResult(True)

        if kind == "voice":
            if await self.is_premium(user_id):
                return AccessResult(True)
            return AccessResult(False, PAYWALL_VOICE)

        if kind == "sfw":
            if await self.is_super(user_id):
                limit = self.settings.super_sfw_daily_limit
            elif await self.is_premium(user_id):
                limit = self.settings.premium_sfw_daily_limit
            else:
                limit = self.settings.sfw_free_daily_limit
            if await self._used(user_id, "sfw_selfie") < limit:
                return AccessResult(True)
            return AccessResult(False, PAYWALL_SFW)

        if kind == "nsfw":
            if not await self.is_age_verified(user_id):
                return AccessResult(False, PAYWALL_AGE)
            # NSFW credits work for any age-verified user (bought or referral reward).
            if await self.credits(user_id) > 0:
                return AccessResult(True, use_credit=True)
            if await self.is_super(user_id):
                if await self._used(user_id, "nsfw_image") < self.settings.super_nsfw_daily_limit:
                    return AccessResult(True)
                return AccessResult(False, PAYWALL_NSFW_EXTRA)
            # Free trial: a few free NSFW images for new users, then hard paywall.
            if await self.db.get_trial_nsfw_used(user_id) < self.settings.free_trial_nsfw_count:
                return AccessResult(True)
            return AccessResult(False, PAYWALL_SUPER)

        return AccessResult(True)

    async def commit(self, user_id: int, kind: str, result: AccessResult) -> None:
        """Record the usage after a successful send; consume a credit if extra."""
        if kind == "voice":
            return
        key = "nsfw_image" if kind == "nsfw" else "sfw_selfie"
        await self.db.increment_usage(user_id, key, self._today())
        if kind == "nsfw":
            if result.use_credit:
                await self.db.consume_nsfw_credit(user_id)
            elif not await self.is_super(user_id):
                # free-trial consumption
                await self.db.increment_trial_nsfw(user_id)
