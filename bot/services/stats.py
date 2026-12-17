"""Stats aggregation for the owner dashboard and daily summary."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from bot.container import Container


async def build_stats_text(container: Container) -> str:
    """Return an English-formatted stats summary for the bot owner."""
    settings = container.settings
    day = datetime.now(ZoneInfo(settings.timezone)).strftime("%Y-%m-%d")
    s = await container.db.get_stats(day)

    kinds = s["images_by_kind"]
    lines = [
        "📊 Aura — stats",
        f"• users: {s['total_users']} total · {s['new_today']} new today · {s['active_today']} active today",
        f"• subscriptions: Free {s['tiers']['free']} · Premium {s['tiers']['premium']} · Super {s['tiers']['super']}",
        f"• photos today: {s['images_today']} · total: {s['images_total']} (sfw {kinds['sfw']})",
        f"• invites (referral): {s['referrals']}",
        f"• revenue today: {s['revenue_today']}⭐ ({s['payments_today']} payments) · total: {s['revenue_total']}⭐",
        f"• refunds: {s['refunds_total']}",
    ]
    return "\n".join(lines)
