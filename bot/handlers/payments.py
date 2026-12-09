"""Monetization: /premium menu, Telegram Stars invoices and payment handling."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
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

CURRENCY = "XTR"  # Telegram Stars

# Payload strings are persisted in the payments table and embedded in
# already-sent invoices — never rename them.
PAYLOAD_PREMIUM = "premium_30"
PAYLOAD_SUPER = "super_30"
PAYLOAD_NSFW_PACK = "nsfw_5"
PAYLOAD_NSFW_ONE = "nsfw_1"


@dataclass(frozen=True)
class Product:
    payload: str
    title: str
    description: str
    stars: int
    tier: str | None = None  # subscription tier granted
    days: int = 0  # subscription days granted
    credits: int = 0  # NSFW credits granted


def get_product(payload: str, container: Container) -> Product | None:
    """Single source of truth for what each payload costs and grants."""
    s = container.settings
    days = s.subscription_days
    catalog = {
        PAYLOAD_PREMIUM: Product(
            PAYLOAD_PREMIUM, f"Aura Premium ({days} zile)",
            f"Voce + selfie-uri pentru {days} de zile", s.premium_stars, tier="premium", days=days,
        ),
        PAYLOAD_SUPER: Product(
            PAYLOAD_SUPER, f"Aura Super Premium ({days} zile)",
            f"Tot + poze speciale pentru {days} de zile", s.super_premium_stars, tier="super", days=days,
        ),
        PAYLOAD_NSFW_PACK: Product(
            PAYLOAD_NSFW_PACK, f"Pack {s.nsfw_pack_size} poze speciale",
            f"{s.nsfw_pack_size} poze speciale în plus", s.nsfw_pack_stars, credits=s.nsfw_pack_size,
        ),
        PAYLOAD_NSFW_ONE: Product(
            PAYLOAD_NSFW_ONE, "1 poză specială", "1 poză specială în plus",
            s.nsfw_extra_stars, credits=1,
        ),
    }
    return catalog.get(payload)


def _menu_keyboard(container: Container, age_verified: bool, is_super: bool) -> InlineKeyboardMarkup:
    s = container.settings
    rows: list[list[InlineKeyboardButton]] = []
    if s.miniapp_url:
        rows.append([InlineKeyboardButton(text="Deschide Aura 💎", web_app=WebAppInfo(url=s.miniapp_url))])
    if not age_verified:
        rows.append([InlineKeyboardButton(text="Sunt major (18+) ✅", callback_data="confirm_18")])
    days = s.subscription_days
    # A Super user buying Premium would only get a pro-rated Super extension —
    # don't offer it; they renew Super instead.
    if not is_super:
        rows.append([InlineKeyboardButton(
            text=f"Premium — {s.premium_stars}⭐ / {days} zile", callback_data="buy_premium")])
    rows.append([InlineKeyboardButton(
        text=f"Super Premium — {s.super_premium_stars}⭐ / {days} zile"
        + (" (prelungire)" if is_super else ""),
        callback_data="buy_super",
    )])
    # Extra NSFW packs only for Super users (the paid NSFW tier).
    if is_super and age_verified:
        rows.append([InlineKeyboardButton(
            text=f"Pack {s.nsfw_pack_size} poze — {s.nsfw_pack_stars}⭐", callback_data="buy_nsfw5")])
        rows.append([InlineKeyboardButton(
            text=f"1 poză — {s.nsfw_extra_stars}⭐", callback_data="buy_nsfw1")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _menu_markup_for(container: Container, user_id: int) -> InlineKeyboardMarkup:
    age_verified = await container.billing.is_age_verified(user_id)
    is_super = await container.billing.is_super(user_id)
    return _menu_keyboard(container, age_verified, is_super)



@router.message(Command("premium"))
async def on_premium(message: Message, container: Container) -> None:
    text = (
        "hei, vrei mai mult de la mine? 😏\n\n"
        "• <b>Premium</b> — voce + selfie-uri (limita zilnică generoasă)\n"
        "• <b>Super Premium</b> — tot ce e mai sus + pozele speciale, doar 18+\n"
        "• poze speciale în plus — cumpără un pack când rămâi fără\n\n"
        "alege:"
    )
    await message.answer(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=await _menu_markup_for(container, message.from_user.id),
    )


@router.callback_query(F.data == "open_premium")
async def on_open_premium(callback: CallbackQuery, container: Container) -> None:
    await callback.answer()
    await callback.message.answer(
        "alege ce ți se potrivește:",
        reply_markup=await _menu_markup_for(container, callback.from_user.id),
    )


@router.callback_query(F.data == "confirm_18")
async def on_confirm_18(callback: CallbackQuery, container: Container) -> None:
    await container.billing.mark_age_verified(callback.from_user.id)
    await callback.answer("gata, mulțumesc 😏")
    try:
        await callback.message.edit_reply_markup(
            reply_markup=await _menu_markup_for(container, callback.from_user.id)
        )
    except Exception:  # message too old / markup unchanged
        logger.debug("confirm_18: could not edit markup", exc_info=True)


_BUY_CALLBACKS = {
    "buy_premium": PAYLOAD_PREMIUM,
    "buy_super": PAYLOAD_SUPER,
    "buy_nsfw5": PAYLOAD_NSFW_PACK,
    "buy_nsfw1": PAYLOAD_NSFW_ONE,
}


@router.callback_query(F.data.in_(set(_BUY_CALLBACKS)))
async def on_buy(callback: CallbackQuery, container: Container) -> None:
    product = get_product(_BUY_CALLBACKS[callback.data], container)
    if product is None:  # pragma: no cover - catalog and callbacks are in sync
        await callback.answer()
        return
    if product.credits and not await container.billing.is_super(callback.from_user.id):
        await callback.answer("pozele speciale sunt doar pentru Super Premium 🔥", show_alert=True)
        return
    await callback.answer()
    await container.bot.send_invoice(
        chat_id=callback.from_user.id,
        title=product.title,
        description=product.description,
        payload=product.payload,
        currency=CURRENCY,
        prices=[LabeledPrice(label=product.title, amount=product.stars)],
    )


async def validate_pre_checkout(
    container: Container, user_id: int, payload: str, currency: str, total_amount: int
) -> str | None:
    """Return an error message for the user, or ``None`` if the order is OK."""
    product = get_product(payload, container)
    if product is None:
        return "produs necunoscut. deschide din nou /premium"
    if currency != CURRENCY or total_amount != product.stars:
        # Stale invoice (price changed since it was sent).
        return "prețul s-a schimbat. deschide din nou /premium pentru oferta actuală"
    if product.credits and not await container.billing.is_age_verified(user_id):
        return "pozele speciale sunt doar pentru majori (18+). confirmă vârsta în /premium"
    return None


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery, container: Container) -> None:
    # Telegram requires an answer within 10 seconds — keep this cheap.
    try:
        error = await validate_pre_checkout(
            container, query.from_user.id, query.invoice_payload, query.currency, query.total_amount
        )
    except Exception:
        logger.exception("pre-checkout validation failed")
        error = "ceva n-a mers, încearcă din nou în câteva minute"
    if error:
        logger.warning(
            "Rejected pre-checkout from %s (payload=%s, %s %s): %s",
            query.from_user.id, query.invoice_payload, query.total_amount, query.currency, error,
        )
        await query.answer(ok=False, error_message=error)
    else:
        await query.answer(ok=True)



async def fulfil_payment(
    container: Container,
    user_id: int,
    payload: str,
    total_amount: int,
    charge_id: str | None,
) -> Product | None:
    """Record + deliver a purchase exactly once. Returns the product granted,
    or ``None`` when this charge was already processed or the payload is unknown."""
    now = datetime.now(ZoneInfo(container.settings.timezone)).isoformat()
    if not await container.db.record_payment(user_id, payload, total_amount, now, charge_id):
        logger.warning("Duplicate successful_payment %s for user %s — ignored", charge_id, user_id)
        return None
    product = get_product(payload, container)
    if product is None:
        logger.error("Unknown payment payload %s for user %s (charge %s)", payload, user_id, charge_id)
        return None
    if product.tier:
        await container.billing.grant(user_id, product.tier, product.days)
    if product.credits:
        await container.billing.add_credits(user_id, product.credits)
    logger.info("Payment %s: user %s bought %s for %s⭐", charge_id, user_id, payload, total_amount)
    return product


async def _notify_owner(container: Container, text: str) -> None:
    owner_id = container.settings.owner_id
    if owner_id is None:
        return
    try:
        await container.bot.send_message(owner_id, text)
    except Exception:
        logger.exception("Failed to notify owner")


@router.message(F.successful_payment)
async def on_successful_payment(message: Message, container: Container) -> None:
    payment = message.successful_payment
    user_id = message.from_user.id
    try:
        product = await fulfil_payment(
            container, user_id, payment.invoice_payload, payment.total_amount,
            payment.telegram_payment_charge_id,
        )
    except Exception:
        logger.exception("Failed to fulfil payment %s", payment.telegram_payment_charge_id)
        await message.answer(
            "plata a ajuns, dar ceva n-a mers la activare 😔 scrie /paysupport și rezolv imediat"
        )
        await _notify_owner(
            container,
            f"⚠️ plată neactivată: user {user_id}, {payment.invoice_payload}, "
            f"{payment.total_amount}⭐, charge {payment.telegram_payment_charge_id}",
        )
        return
    if product is None:
        return

    if product.tier:
        tier, until = await container.billing.subscription(user_id)
        until_txt = ""
        if until:
            local = until.astimezone(ZoneInfo(container.settings.timezone))
            until_txt = " până pe " + local.strftime("%d.%m.%Y")
        if tier == "super":
            await message.answer(f"mhm, Super Premium 🔥{until_txt} — acum poți cere și pozele speciale")
        else:
            await message.answer(f"gata, ești Premium 💕{until_txt} — cere-mi voce și selfie-uri")
    elif product.credits == 1:
        await message.answer("ți-am adăugat o poză specială 😏")
    else:
        await message.answer(f"ți-am adăugat {product.credits} poze speciale 😏")



async def apply_refund(container: Container, charge_id: str) -> dict | None:
    """Revoke what a refunded payment granted (idempotent). Returns the payment row."""
    payment = await container.db.get_payment(charge_id)
    if payment is None or not await container.db.mark_payment_refunded(charge_id):
        return None
    product = get_product(payment["payload"], container)
    user_id = payment["user_id"]
    if product is not None:
        if product.tier:
            await container.billing.revoke(user_id, product.tier, product.days)
        if product.credits:
            await container.billing.remove_credits(user_id, product.credits)
    logger.info("Refund applied for charge %s (user %s, %s)", charge_id, user_id, payment["payload"])
    return payment


@router.message(F.refunded_payment)
async def on_refunded_payment(message: Message, container: Container) -> None:
    """Telegram sends this service message when a Stars payment is refunded."""
    refund = message.refunded_payment
    payment = await apply_refund(container, refund.telegram_payment_charge_id)
    if payment is not None:
        await message.answer("plata a fost rambursată, iar beneficiile ei au fost retrase.")


@router.message(Command("paysupport"))
async def on_paysupport(message: Message, container: Container) -> None:
    """Payment support command (expected by Telegram for bots selling digital goods)."""
    user_id = message.from_user.id
    payments = await container.db.get_payments(user_id, limit=5)
    lines = [
        "💳 suport plăți",
        "dacă ai o problemă cu o plată, scrie-mi aici detaliile și te ajut cât mai repede.",
    ]
    if payments:
        lines.append("\nultimele tale plăți:")
        for p in payments:
            status = " (rambursată)" if p["refunded"] else ""
            lines.append(f"• {p['created_at'][:10]} — {p['payload']} — {p['stars']}⭐{status}")
    await message.answer("\n".join(lines))
    username = message.from_user.username or "-"
    await _notify_owner(container, f"💳 /paysupport de la user {user_id} (@{username})")


@router.message(Command("refund"))
async def on_refund(message: Message, command: CommandObject, container: Container) -> None:
    """Owner-only: /refund <user_id> <charge_id> — refund a Stars payment."""
    if not await container.billing.is_owner(message.from_user.id):
        return
    parts = (command.args or "").split()
    if len(parts) != 2 or not parts[0].isdigit():
        await message.answer("folosire: /refund <user_id> <telegram_payment_charge_id>")
        return
    user_id, charge_id = int(parts[0]), parts[1]
    payment = await container.db.get_payment(charge_id)
    if payment is None or payment["user_id"] != user_id:
        await message.answer("plata nu a fost găsită pentru acest user.")
        return
    if payment["refunded"]:
        await message.answer("plata e deja rambursată.")
        return
    try:
        await container.bot.refund_star_payment(user_id=user_id, telegram_payment_charge_id=charge_id)
    except Exception as exc:
        logger.exception("refund_star_payment failed")
        await message.answer(f"rambursarea a eșuat: {exc}")
        return
    await apply_refund(container, charge_id)
    await message.answer(f"✅ rambursat {payment['stars']}⭐ ({payment['payload']}) pentru {user_id}")

