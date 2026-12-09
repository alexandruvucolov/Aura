"""Stats aggregation for the owner dashboard and daily summary."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from bot.container import Container


async def build_stats_text(container: Container) -> str:
    """Return a Romanian-formatted stats summary for the bot owner."""
    settings = container.settings
    day = datetime.now(ZoneInfo(settings.timezone)).strftime("%Y-%m-%d")
    s = await container.db.get_stats(day)

    kinds = s["images_by_kind"]
    lines = [
        "📊 Aura — statistici",
        f"• utilizatori: {s['total_users']} total · {s['new_today']} noi azi · {s['active_today']} activi azi",
        f"• abonamente: Free {s['tiers']['free']} · Premium {s['tiers']['premium']} · Super {s['tiers']['super']}",
        f"• majori (18+): {s['age_verified']}",
        f"• poze azi: {s['images_today']} · total: {s['images_total']} "
        f"(nsfw {kinds['nsfw']} / sfw {kinds['sfw']} / undress {kinds['undress']})",
        f"• invitați (referral): {s['referrals']}",
        f"• poze speciale în rezervă: {s['credits_outstanding']}",
        f"• venit azi: {s['revenue_today']}⭐ ({s['payments_today']} plăți) · total: {s['revenue_total']}⭐",
        f"• rambursări: {s['refunds_total']}",
    ]
    return "\n".join(lines)
