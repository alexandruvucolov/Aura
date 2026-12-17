"""Command handlers: /start, /reset, /memory, /status, /gallery, /referral."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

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
    try:
        await container.bot.send_message(referrer_id, "someone signed up with your link 🎉 thank you!")
    except Exception:
        logger.exception("Failed to notify referrer %s", referrer_id)


@router.message(CommandStart())
async def on_start(message: Message, container: Container) -> None:
    user_id = message.from_user.id
    now = datetime.now(ZoneInfo(container.settings.timezone)).isoformat()
    if await container.db.ensure_user(user_id, now):
        await _handle_referral(message, container, user_id)
    text = (
        f"hey, I'm {PERSONA_NAME} ✨ — your AI companion\n"
        "you're finally here. write to me like a friend.\n\n"
        "a few things I can do:\n"
        "/premium — see subscriptions and photos 💎\n"
        "/status — see your subscription and remaining photos\n"
        "/gallery — your saved photos\n"
        "/referral — invite friends and earn rewards\n"
        "/reset — clear recent history\n"
        "/memory — see or delete what I remember about you"
    )
    reply_markup = None
    if container.settings.miniapp_url:
        reply_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Open Aura 💎", web_app=WebAppInfo(url=container.settings.miniapp_url))]
            ]
        )
    await message.answer(text, reply_markup=reply_markup)


@router.message(Command("reset"))
async def on_reset(message: Message, container: Container) -> None:
    await container.db.clear_messages(message.from_user.id)
    await message.answer("done — we're starting fresh. what's up?")


MEMORY_EMPTY = "I don't have anything saved about you yet. let's chat 🙂"
MEMORY_SHOWN = 30  # newest facts listed (keeps the message and keyboard small)
MEMORY_FACT_CHARS = 120


def _memory_view(facts: list[dict]) -> tuple[str, InlineKeyboardMarkup | None]:
    """Render the /memory message: a numbered list plus one delete button per fact."""
    if not facts:
        return MEMORY_EMPTY, None
    shown = facts[:MEMORY_SHOWN]
    lines = ["here's what I remember (tap a number to make me forget it):"]
    for number, fact in enumerate(shown, start=1):
        content = fact["content"]
        if len(content) > MEMORY_FACT_CHARS:
            content = content[: MEMORY_FACT_CHARS - 1] + "…"
        lines.append(f"{number}. {content}")
    if len(facts) > len(shown):
        lines.append(f"…and {len(facts) - len(shown)} older ones")
    buttons = [
        InlineKeyboardButton(text=f"🗑 {number}", callback_data=f"mem_del:{fact['id']}")
        for number, fact in enumerate(shown, start=1)
    ]
    rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
    rows.append([InlineKeyboardButton(text="Forget everything", callback_data="mem_clear")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


async def _refresh_memory(callback: CallbackQuery, container: Container) -> None:
    """Re-render the /memory message after a change."""
    facts = await container.db.get_facts(callback.from_user.id)
    text, markup = _memory_view(facts)
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except Exception:
        logger.debug("memory message not refreshed", exc_info=True)


@router.message(Command("memory"))
async def on_memory(message: Message, container: Container) -> None:
    facts = await container.db.get_facts(message.from_user.id)
    text, markup = _memory_view(facts)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("mem_del:"))
async def on_memory_delete(callback: CallbackQuery, container: Container) -> None:
    try:
        fact_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer()
        return
    deleted = await container.db.delete_fact(callback.from_user.id, fact_id)
    await callback.answer("forgotten" if deleted else "that one is already gone")
    await _refresh_memory(callback, container)


@router.callback_query(F.data == "mem_clear")
async def on_memory_clear(callback: CallbackQuery, container: Container) -> None:
    await callback.answer()
    confirm = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Yes, forget everything", callback_data="mem_clear_yes")],
            [InlineKeyboardButton(text="Keep them", callback_data="mem_keep")],
        ]
    )
    try:
        await callback.message.edit_reply_markup(reply_markup=confirm)
    except Exception:
        logger.debug("memory confirm keyboard not shown", exc_info=True)


@router.callback_query(F.data == "mem_clear_yes")
async def on_memory_clear_confirmed(callback: CallbackQuery, container: Container) -> None:
    await container.db.clear_facts(callback.from_user.id)
    await callback.answer("all forgotten")
    await _refresh_memory(callback, container)


@router.callback_query(F.data == "mem_keep")
async def on_memory_keep(callback: CallbackQuery, container: Container) -> None:
    await callback.answer()
    await _refresh_memory(callback, container)


@router.message(Command("status"))
async def on_status(message: Message, container: Container) -> None:
    """Show the user's subscription tier, expiry and daily usage."""
    user_id = message.from_user.id
    billing = container.billing
    db = container.db
    settings = container.settings

    tier = await billing.tier(user_id)
    owner = await billing.is_owner(user_id)

    tz = ZoneInfo(settings.timezone)
    today = datetime.now(tz).strftime("%Y-%m-%d")
    sfw_used = await db.get_usage(user_id, "sfw_selfie", today)

    tier_labels = {"free": "Free", "premium": "Premium 💕", "super": "Super Premium 🔥"}
    lines = ["💎 here's where we stand:"]
    lines.append(f"• subscription: {tier_labels.get(tier, tier)}")

    if owner:
        lines.append("• (owner — everything unlimited)")
    else:
        _, until = await billing.subscription(user_id)
        if until:
            lines.append(f"• expires: {until.astimezone(tz).strftime('%d.%m.%Y %H:%M')}")

    if tier == "super" or owner:
        sfw_limit = settings.super_sfw_daily_limit
    elif tier == "premium":
        sfw_limit = settings.premium_sfw_daily_limit
    else:
        sfw_limit = settings.sfw_free_daily_limit
    lines.append(f"• selfies today: {sfw_used}/{sfw_limit}")

    await message.answer("\n".join(lines))


@router.message(Command("gallery"))
async def on_gallery(message: Message, container: Container) -> None:
    """Send the user's most recent saved images."""
    user_id = message.from_user.id
    rows = await container.db.get_images(user_id, limit=10)
    if not rows:
        await message.answer("you don't have any saved photos yet. ask me for a selfie 😊")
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
        await message.answer("I couldn't find the saved photos 😕")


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
        await message.answer("the referral link isn't available right now.")
        return
    count = await container.db.get_referral_count(user_id)
    lines = [
        "💎 invite your friends:",
        f"• your link: https://t.me/{username}?start=ref_{user_id}",
        f"• friends invited: {count}",
    ]
    settings = container.settings
    if settings.referral_reward_days:
        lines.append(f"• reward: {settings.referral_reward_days} Premium days / invite")
    await message.answer("\n".join(lines))


@router.message(Command("stats"))
async def on_stats(message: Message, container: Container) -> None:
    """Owner-only dashboard."""
    if not await container.billing.is_owner(message.from_user.id):
        return
    await message.answer(await stats.build_stats_text(container))
