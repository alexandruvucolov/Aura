"""Monetization: /premium menu, Telegram Stars invoices and payment handling."""

from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)

from bot.container import Container

logger = logging.getLogger(__name__)

router = Router(name="payments")

PAYLOAD_PREMIUM = "premium_30"
PAYLOAD_SUPER = "super_30"
PAYLOAD_NSFW_PACK = "nsfw_5"
PAYLOAD_NSFW_ONE = "nsfw_1"


def _menu_keyboard(age_verified: bool, is_super: bool, miniapp_url: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if miniapp_url:
        rows.append([InlineKeyboardButton(text="Deschide Aura 💎", web_app=WebAppInfo(url=miniapp_url))])
    if not age_verified:
        rows.append([InlineKeyboardButton(text="Sunt major (18+) ✅", callback_data="confirm_18")])
    rows.append([InlineKeyboardButton(text="Premium — 300⭐ / 30 zile", callback_data="buy_premium")])
    rows.append([InlineKeyboardButton(text="Super Premium — 900⭐ / 30 zile", callback_data="buy_super")])
    # Extra NSFW packs only make sense for Super users — NSFW is Super-only, so
    # showing these to free/premium users lets them pay for credits they can't use.
    if is_super and age_verified:
        rows.append([InlineKeyboardButton(text="Pack 5 poze — 400⭐", callback_data="buy_nsfw5")])
        rows.append([InlineKeyboardButton(text="1 poză — 80⭐", callback_data="buy_nsfw1")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("premium"))
async def on_premium(message: Message, container: Container) -> None:
    user_id = message.from_user.id
    age_verified = await container.billing.is_age_verified(user_id)
    is_super = await container.billing.is_super(user_id)
    text = (
        "hei, vrei mai mult de la mine? 😏\n\n"
        "• <b>Premium</b> — voce + selfie-uri (limita zilnică generoasă)\n"
        "• <b>Super Premium</b> — tot ce e mai sus + pozele speciale, doar 18+\n"
        "• poze speciale în plus — cumpără un pack când rămâi fără\n\n"
        "alege:"
    )
    await message.answer(text, reply_markup=_menu_keyboard(age_verified, is_super, container.settings.miniapp_url))


@router.callback_query(F.data == "open_premium")
async def on_open_premium(callback: CallbackQuery, container: Container) -> None:
    await callback.answer()
    user_id = callback.from_user.id
    age_verified = await container.billing.is_age_verified(user_id)
    is_super = await container.billing.is_super(user_id)
    await callback.message.answer(
        "alege ce ți se potrivește:", reply_markup=_menu_keyboard(age_verified, is_super, container.settings.miniapp_url)
    )


@router.callback_query(F.data == "confirm_18")
async def on_confirm_18(callback: CallbackQuery, container: Container) -> None:
    await container.billing.mark_age_verified(callback.from_user.id)
    await callback.answer("gata, mulțumesc 😏")
    is_super = await container.billing.is_super(callback.from_user.id)
    await callback.message.edit_reply_markup(reply_markup=_menu_keyboard(True, is_super, container.settings.miniapp_url))


@router.callback_query(F.data == "buy_premium")
async def on_buy_premium(callback: CallbackQuery, container: Container) -> None:
    await _send_invoice(
        callback, container, PAYLOAD_PREMIUM,
        "Aura Premium (30 zile)", "Voce + selfie-uri pentru 30 de zile",
        container.settings.premium_stars,
    )


@router.callback_query(F.data == "buy_super")
async def on_buy_super(callback: CallbackQuery, container: Container) -> None:
    await _send_invoice(
        callback, container, PAYLOAD_SUPER,
        "Aura Super Premium (30 zile)", "Tot + poze speciale pentru 30 de zile",
        container.settings.super_premium_stars,
    )


@router.callback_query(F.data == "buy_nsfw5")
async def on_buy_nsfw5(callback: CallbackQuery, container: Container) -> None:
    if not await container.billing.is_super(callback.from_user.id):
        await callback.answer("pozele speciale sunt doar pentru Super Premium 🔥", show_alert=True)
        return
    await _send_invoice(
        callback, container, PAYLOAD_NSFW_PACK,
        "Pack 5 poze speciale", "5 poze speciale în plus",
        container.settings.nsfw_pack_stars,
    )


@router.callback_query(F.data == "buy_nsfw1")
async def on_buy_nsfw1(callback: CallbackQuery, container: Container) -> None:
    if not await container.billing.is_super(callback.from_user.id):
        await callback.answer("pozele speciale sunt doar pentru Super Premium 🔥", show_alert=True)
        return
    await _send_invoice(
        callback, container, PAYLOAD_NSFW_ONE,
        "1 poză specială", "1 poză specială în plus",
        container.settings.nsfw_extra_stars,
    )


async def _send_invoice(
    callback: CallbackQuery,
    container: Container,
    payload: str,
    title: str,
    description: str,
    stars: int,
) -> None:
    await callback.answer()
    await container.bot.send_invoice(
        chat_id=callback.from_user.id,
        title=title,
        description=description,
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=stars)],
    )


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery) -> None:
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def on_successful_payment(message: Message, container: Container) -> None:
    payment = message.successful_payment
    payload = payment.invoice_payload
    user_id = message.from_user.id

    now = datetime.now(ZoneInfo(container.settings.timezone)).isoformat()
    await container.db.record_payment(user_id, payload, payment.total_amount, now)

    if payload == PAYLOAD_PREMIUM:
        await container.billing.grant(user_id, "premium", container.settings.subscription_days)
        await message.answer("gata, ești Premium 💕 cere-mi voce și selfie-uri")
    elif payload == PAYLOAD_SUPER:
        await container.billing.grant(user_id, "super", container.settings.subscription_days)
        await message.answer("mhm, Super Premium 🔥 acum poți cere și pozele speciale")
    elif payload == PAYLOAD_NSFW_PACK:
        await container.billing.add_credits(user_id, container.settings.nsfw_pack_size)
        await message.answer(f"ți-am adăugat {container.settings.nsfw_pack_size} poze speciale 😏")
    elif payload == PAYLOAD_NSFW_ONE:
        await container.billing.add_credits(user_id, 1)
        await message.answer("ți-am adăugat o poză specială 😏")
    else:
        logger.warning("Unknown payment payload %s for user %s", payload, user_id)
