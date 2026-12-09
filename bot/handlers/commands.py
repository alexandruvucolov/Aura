"""Command handlers: /start, /reset, /memory, /status, /gallery, /referral."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from bot.container import Container
from bot.persona import PERSONA_NAME
from bot.services import images, stats

logger = logging.getLogger(__name__)

router = Router(name="commands")


async def _handle_referral(message: Message, container: Container, user_id: int) -> None:
    """Record a referral from a /start ref_<id> deep link and reward the referrer.

    Only called for brand-new users — otherwise existing users could be
    "referred" (or refer each other) just to farm rewards.
    """
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].startswith("ref_"):
        return
    try:
        referrer_id = int(parts[1][4:])
    except ValueError:
        return
    if referrer_id == user_id or await container.db.get_user(referrer_id) is None:
        return  # self-referral or a made-up referrer id
    if not await container.db.add_referral(referrer_id, user_id):
        return
    settings = container.settings
    if settings.referral_reward_days:
        await container.billing.grant(referrer_id, "premium", settings.referral_reward_days)
    if settings.referral_reward_credits:
        await container.billing.add_credits(referrer_id, settings.referral_reward_credits)
    try:
        await container.bot.send_message(referrer_id, "cineva s-a înscris cu linkul tău 🎉 mulțumesc!")
    except Exception:
        logger.exception("Failed to notify referrer %s", referrer_id)


@router.message(CommandStart())
async def on_start(message: Message, container: Container) -> None:
    user_id = message.from_user.id
    now = datetime.now(ZoneInfo(container.settings.timezone)).isoformat()
    if await container.db.ensure_user(user_id, now):
        await _handle_referral(message, container, user_id)
    text = (
        f"hei, sunt {PERSONA_NAME} ✨ — companionul tău AI\n"
        "în sfârșit ai venit. scrie-mi ca unui prieten.\n\n"
        "câteva lucruri pe care le pot face:\n"
        "/premium — vezi abonamentele și pozele 💎\n"
        "/status — vezi abonamentul și pozele rămase\n"
        "/gallery — pozele tale salvate\n"
        "/referral — invită prieteni și primești recompense\n"
        "/reset — șterg istoricul recent\n"
        "/memory — vezi ce îmi amintesc despre tine"
    )
    reply_markup = None
    if container.settings.miniapp_url:
        reply_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Deschide Aura 💎", web_app=WebAppInfo(url=container.settings.miniapp_url))]
            ]
        )
    await message.answer(text, reply_markup=reply_markup)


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
        _, until = await billing.subscription(user_id)
        if until:
            lines.append(f"• expiră: {until.astimezone(tz).strftime('%d.%m.%Y %H:%M')}")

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
    elif credits > 0:
        # Credits (e.g. referral rewards) also work without Super.
        lines.append(f"• poze speciale în rezervă: {credits}")
    else:
        lines.append("• poze speciale: doar Super Premium 🔥")

    await message.answer("\n".join(lines))


@router.message(Command("gallery"))
async def on_gallery(message: Message, container: Container) -> None:
    """Send the user's most recent saved images."""
    user_id = message.from_user.id
    rows = await container.db.get_images(user_id, limit=10)
    if not rows:
        await message.answer("încă nu ai poze salvate. cere-mi un selfie 😊")
        return
    sent = 0
    for row in rows:
        path = images.image_path(container.settings, row["file_path"])
        if not os.path.exists(path):
            continue
        try:
            await message.answer_photo(FSInputFile(path))
            sent += 1
        except Exception:
            logger.exception("gallery send failed for image %s", row["id"])
    if sent == 0:
        await message.answer("n-am găsit pozele salvate 😕")


@router.message(Command("referral"))
async def on_referral(message: Message, container: Container) -> None:
    """Show the user's referral link and rewards."""
    user_id = message.from_user.id
    username = container.settings.bot_username
    if not username:
        try:
            username = (await container.bot.get_me()).username
        except Exception:
            username = None
    if not username:
        await message.answer("linkul de referință nu e disponibil momentan.")
        return
    count = await container.db.get_referral_count(user_id)
    lines = [
        "💎 invită-ți prietenii:",
        f"• linkul tău: https://t.me/{username}?start=ref_{user_id}",
        f"• prieteni invitați: {count}",
    ]
    settings = container.settings
    if settings.referral_reward_days:
        lines.append(f"• recompensă: {settings.referral_reward_days} zile Premium / invitat")
    if settings.referral_reward_credits:
        lines.append(f"• recompensă: {settings.referral_reward_credits} poze speciale / invitat")
    await message.answer("\n".join(lines))


@router.message(Command("stats"))
async def on_stats(message: Message, container: Container) -> None:
    """Owner-only dashboard."""
    if not await container.billing.is_owner(message.from_user.id):
        return
    await message.answer(await stats.build_stats_text(container))
