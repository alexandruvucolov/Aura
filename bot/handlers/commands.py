"""Command handlers: /start, /reset, /memory, /status."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

from bot.container import Container
from bot.persona import PERSONA_NAME

router = Router(name="commands")


@router.message(CommandStart())
async def on_start(message: Message, container: Container) -> None:
    await container.db.ensure_user(message.from_user.id)
    text = (
        f"hei, sunt {PERSONA_NAME} ✨\n"
        "în sfârșit ai venit. scrie-mi ca unui prieten.\n\n"
        "câteva lucruri pe care le pot face:\n"
        "/premium — vezi abonamentele și pozele 💎\n"
        "/status — vezi abonamentul și pozele rămase\n"
        "/reset — șterg istoricul recent\n"
        "/memory — vezi ce îmi amintesc despre tine"
    )
    await message.answer(text)


@router.message(Command("reset"))
async def on_reset(message: Message, container: Container) -> None:
    await container.db.clear_messages(message.from_user.id)
    await message.answer("gata — o luăm de la capăt. ce faci?")


@router.message(Command("memory"))
async def on_memory(message: Message, container: Container) -> None:
    facts = await container.db.get_facts(message.from_user.id)
    if not facts:
        await message.answer("nu am nimic salvat despre tine încă. hai să vorbim 🙂")
        return
    lines = "\n".join(f"• {fact['content']}" for fact in facts)
    await message.answer(f"uite ce îmi amintesc:\n{lines}")


@router.message(Command("status"))
async def on_status(message: Message, container: Container) -> None:
    """Show the user's subscription tier, expiry, credits and daily usage."""
    user_id = message.from_user.id
    billing = container.billing
    db = container.db
    settings = container.settings

    tier = await billing.tier(user_id)
    credits = await billing.credits(user_id)
    owner = await billing.is_owner(user_id)

    tz = ZoneInfo(settings.timezone)
    today = datetime.now(tz).strftime("%Y-%m-%d")
    sfw_used = await db.get_usage(user_id, "sfw_selfie", today)
    nsfw_used = await db.get_usage(user_id, "nsfw_image", today)

    tier_labels = {"free": "Free", "premium": "Premium 💕", "super": "Super Premium 🔥"}
    lines = ["💎 uite ce avem:"]
    lines.append(f"• abonament: {tier_labels.get(tier, tier)}")

    if owner:
        lines.append("• (owner — totul nelimitat)")
    else:
        row = await db.get_billing(user_id)
        until = (row or {}).get("premium_until")
        if until and tier in ("premium", "super"):
            try:
                exp = datetime.fromisoformat(until).astimezone(tz)
                lines.append(f"• expiră: {exp.strftime('%d.%m.%Y')}")
            except (ValueError, TypeError):
                pass

    if tier == "super" or owner:
        sfw_limit = settings.super_sfw_daily_limit
    elif tier == "premium":
        sfw_limit = settings.premium_sfw_daily_limit
    else:
        sfw_limit = settings.sfw_free_daily_limit
    lines.append(f"• selfie-uri azi: {sfw_used}/{sfw_limit}")

    if tier == "super" or owner:
        lines.append(f"• poze speciale azi: {nsfw_used}/{settings.super_nsfw_daily_limit}")
        lines.append(f"• poze speciale în rezervă: {credits}")
    else:
        lines.append("• poze speciale: doar Super Premium 🔥")

    await message.answer("\n".join(lines))
