"""Main message handler with debouncing, typing simulation and multi-bubble output."""

from __future__ import annotations

import asyncio
import logging
import os
import random
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot.container import Container
from bot.persona import (
    FALLBACK_REPLIES,
    IDENTITY_REPLIES,
    NSFW_CANNED_REPLIES,
    PHOTO_ACK_REPLIES,
    SELFIE_APPEARANCE_BASE,
    SELFIE_REPLIES,
    VOICE_REPLIES,
    build_selfie_prompt,
    build_system_prompt,
)
from bot.services import images, llm, media, stt

logger = logging.getLogger(__name__)

router = Router(name="chat")

DEBOUNCE_MIN = 2.0
DEBOUNCE_MAX = 4.0
TYPING_CHAR_SECONDS = 0.05
TYPING_MAX_SECONDS = 4.0
TYPING_MIN_SECONDS = 0.4


async def _send_bubbles(bot, db, user_id: int, bubbles: list[str]) -> None:
    """Send text bubbles with human-like typing pauses and store them."""
    for bubble in bubbles:
        await bot.send_chat_action(user_id, action="typing")
        pause = min(TYPING_MAX_SECONDS, max(TYPING_MIN_SECONDS, TYPING_CHAR_SECONDS * len(bubble)))
        await asyncio.sleep(pause)
        await bot.send_message(user_id, bubble)
        await db.add_message(user_id, "assistant", bubble)


def _paywall_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Vezi Premium 💎", callback_data="open_premium")]]
    )


def _image_buttons(image_id: int) -> InlineKeyboardMarkup:
    """Regenerate / different-pose buttons attached to a generated image."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Regenerare", callback_data=f"regen:{image_id}"),
                InlineKeyboardButton(text="🎭 Altă poză", callback_data=f"pose:{image_id}"),
            ]
        ]
    )


def _undress_trigger(text: str, trigger: str) -> bool:
    lowered = text.lower()
    words = [w.strip().lower() for w in trigger.split(",")]
    return any(w and w in lowered for w in words)


async def _save_and_send(
    container: Container,
    user_id: int,
    data: bytes,
    kind: str,
    prompt: str | None,
    context: str | None,
    *,
    with_buttons: bool = True,
) -> int:
    """Persist a generated image to disk + DB, then send it (with regen buttons)."""
    rel = images.save_image_bytes(container.settings, user_id, data)
    image_id = await container.db.add_image(user_id, rel, kind, prompt, context)
    reply_markup = _image_buttons(image_id) if with_buttons else None
    await container.bot.send_chat_action(user_id, action="upload_photo")
    await container.bot.send_photo(
        user_id, BufferedInputFile(data, filename="image.png"), reply_markup=reply_markup
    )
    return image_id


async def _handle_undress(container: Container, user_id: int, image_bytes: bytes) -> None:
    """Generate a nude version of an uploaded photo (img2img) and send it."""
    access = await container.billing.check(user_id, "nsfw")
    if not access.allowed:
        await container.bot.send_message(user_id, access.message or "", reply_markup=_paywall_keyboard())
        return
    prompt = (
        f"nude photograph of {SELFIE_APPEARANCE_BASE}, "
        "same pose, angle and background as the uploaded photo, "
        "completely naked, fully nude, full body, detailed hands, detailed feet, "
        "photorealistic, sharp focus"
    )
    image = await media.generate_undress(image_bytes, prompt)
    if image is None:
        await container.bot.send_message(user_id, "ups, nu am reușit să fac poza. încearcă din nou 😔")
        return
    await container.billing.commit(user_id, "nsfw", access)
    await _save_and_send(container, user_id, image, "undress", prompt, None, with_buttons=False)


async def _regenerate(callback: CallbackQuery, container: Container, *, same_prompt: bool) -> None:
    """Re-generate an image from its stored record (regenerate / different pose)."""
    user_id = callback.from_user.id
    try:
        image_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        return
    row = await container.db.get_image(image_id)
    if not row or row["user_id"] != user_id:
        await callback.message.answer("nu am găsit poza.")
        return
    kind = row["kind"]
    if same_prompt and row["prompt"]:
        prompt = row["prompt"]
    else:
        prompt = build_selfie_prompt(row["context"] or "", nsfw=(kind == "nsfw"))
    image = await media.generate_selfie(prompt, use_nsfw_lora=(kind == "nsfw"))
    if image is None:
        await callback.message.answer("ups, nu am reușit. încearcă din nou 😔")
        return
    await _save_and_send(container, user_id, image, kind, prompt, row["context"])


# Users currently generating an image — debounces repeated button taps so each
# tap doesn't queue another (paid) RunPod job.
_generating: set[int] = set()


async def _generate_guarded(
    callback: CallbackQuery,
    container: Container,
    coro,
    start_text: str | None = None,
) -> None:
    """Run an image generation, ignoring taps while one is already in flight."""
    user_id = callback.from_user.id
    if user_id in _generating:
        await callback.answer("deja generez, așteaptă puțin 😅", show_alert=True)
        return
    _generating.add(user_id)
    if start_text:
        await callback.answer(start_text)
    else:
        await callback.answer()
    try:
        await coro
    finally:
        _generating.discard(user_id)


class Debouncer:
    """Buffer rapid-fire messages per user and respond once they pause."""

    def __init__(self, container: Container) -> None:
        self.container = container
        self._buffers: dict[int, list[str]] = {}
        self._tasks: dict[int, asyncio.Task] = {}

    async def enqueue(self, user_id: int, text: str) -> None:
        self._buffers.setdefault(user_id, []).append(text)
        existing = self._tasks.get(user_id)
        if existing and not existing.done():
            existing.cancel()
        delay = random.uniform(DEBOUNCE_MIN, DEBOUNCE_MAX)
        self._tasks[user_id] = asyncio.create_task(self._process_after(user_id, delay))

    async def _process_after(self, user_id: int, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        texts = self._buffers.pop(user_id, [])
        if not texts:
            return
        try:
            await self._respond(user_id, texts)
        except Exception:
            logger.exception("Failed to respond to user %s", user_id)

    async def _respond(self, user_id: int, texts: list[str]) -> None:
        container = self.container
        db = container.db
        bot = container.bot
        combined = "\n".join(texts)
        should_selfie = _should_selfie(combined)
        should_voice = _should_voice(combined)
        nsfw_request = should_selfie and _is_nsfw_request(
            combined, container.settings.nsfw_trigger
        )
        identity_question = any(k in combined.lower() for k in IDENTITY_KEYWORDS)

        tz = ZoneInfo(container.settings.timezone)
        now = datetime.now(tz)
        elapsed = await container.memory.get_elapsed_since_last(user_id, now)
        facts = await container.memory.retrieve_relevant_facts(user_id, combined)
        system = build_system_prompt(now=now, elapsed_since_last=elapsed, facts=facts)
        history = await container.memory.get_context_messages(user_id)

        # Media requests use canned in-character teasers (reliable, never
        # censored) instead of the LLM — DeepSeek's filter otherwise refuses
        # ("I can't send pictures / voice"). The photo/audio itself is still
        # generated from the request below.
        if nsfw_request:
            reply = random.choice(NSFW_CANNED_REPLIES)
        elif should_voice:
            reply = random.choice(VOICE_REPLIES)
        elif should_selfie:
            reply = random.choice(SELFIE_REPLIES)
        else:
            try:
                model = None
                if container.settings.allow_unfiltered and container.settings.uncensored_model:
                    model = container.settings.uncensored_model
                reply = await llm.chat(
                    [{"role": "system", "content": system}, *history],
                    model=model,
                )
            except Exception:
                logger.exception("LLM chat failed")
                reply = None
            if not reply or llm.is_refusal(reply):
                # DeepSeek's content filter returns empty — or a "I'm just an AI
                # assistant" refusal — for identity/romantic questions. Fall back
                # to a canned in-character answer so Aura never breaks character.
                logger.warning("LLM returned empty/refusal (content filter) — using fallback")
                reply = random.choice(IDENTITY_REPLIES if identity_question else FALLBACK_REPLIES)
        bubbles = llm.split_bubbles(reply) or [reply]

        # 1) Text reply — skipped for voice requests (the audio is the message).
        voice_text = " ".join(bubbles)
        if not should_voice:
            await _send_bubbles(bot, db, user_id, bubbles)

        # 2) Then send optional media (selfie / voice) as follow-ups.
        if should_selfie:
            kind = "nsfw" if nsfw_request else "sfw"
            access = await container.billing.check(user_id, kind)
            if not access.allowed:
                await bot.send_message(user_id, access.message or "", reply_markup=_paywall_keyboard())
            else:
                prompt = build_selfie_prompt(combined, nsfw=nsfw_request)
                image = await media.generate_selfie(prompt, use_nsfw_lora=nsfw_request)
                if image is not None:
                    await _save_and_send(container, user_id, image, kind, prompt, combined)
                    await container.billing.commit(user_id, kind, access)

        if should_voice:
            access = await container.billing.check(user_id, "voice")
            if not access.allowed:
                await _send_bubbles(bot, db, user_id, bubbles)
                await bot.send_message(user_id, access.message or "", reply_markup=_paywall_keyboard())
            else:
                audio = await media.synthesize_voice(voice_text)
                logger.info("VOICE handler: audio=%s", "None" if audio is None else f"{len(audio[0])}B {audio[1]}")
                if audio is not None:
                    data, extension = audio
                    await bot.send_chat_action(user_id, action="record_voice")
                    if extension == "ogg":
                        await bot.send_voice(user_id, BufferedInputFile(data, filename="voice.ogg"))
                    else:
                        await bot.send_audio(user_id, BufferedInputFile(data, filename="voice.mp3"))
                    await db.add_message(user_id, "assistant", voice_text)
                    await container.billing.commit(user_id, "voice", access)
                    logger.info("VOICE handler: sent OK")
                else:
                    # TTS failed → fall back to text so the user still gets an answer.
                    await _send_bubbles(bot, db, user_id, bubbles)

        await db.set_last_interaction(user_id, now.isoformat())
        await container.memory.maybe_extract_facts(user_id)


IDENTITY_KEYWORDS = (
    "robot", "chatbot", "asistent", "program", "esti un ai", "esti ai",
    "esti o fata", "esti fata", "esti reala", "esti adevarata", "esti un om",
    "esti om", "esti o persoana", "esti persoana", "iubita mea", "esti iubita",
    "esti un bot", "esti bot",
)

VOICE_KEYWORDS = (
    "voice note", "voice message", "mesaj vocal", "trimite-mi un mesaj vocal",
    "trimite un mesaj vocal", "vorbeste-mi", "vorbește-mi", "cu vocea",
)

SELFIE_KEYWORDS = (
    "selfie", "poza", "poză", "o poza cu tine", "o poză cu tine", "cum arati",
    "cum arăți", "arată-mi", "aratami", "trimite o poza", "trimite o poză",
    "trimite-mi o poza", "trimite-mi o poză", "fă-ți un selfie", "fa-ti un selfie",
    "cum te vezi", "cum arati tu",
)


def _should_voice(combined: str) -> bool:
    lowered = combined.lower()
    return any(keyword in lowered for keyword in VOICE_KEYWORDS)


def _should_selfie(combined: str) -> bool:
    lowered = combined.lower()
    return any(keyword in lowered for keyword in SELFIE_KEYWORDS)


def _is_nsfw_request(combined: str, trigger: str) -> bool:
    lowered = combined.lower()
    words = [word.strip().lower() for word in trigger.split(",")]
    return any(word and word in lowered for word in words)


@router.message(F.text, ~F.text.startswith("/"))
async def on_message(message: Message, container: Container) -> None:
    user_id = message.from_user.id
    text = message.text or ""
    now = datetime.now(ZoneInfo(container.settings.timezone))
    await container.db.record_user_message(user_id, text, now.isoformat())
    if container.debouncer is None:
        container.debouncer = Debouncer(container)
    await container.debouncer.enqueue(user_id, text)


@router.message(F.photo)
async def on_photo(message: Message, container: Container) -> None:
    """Handle an uploaded photo: auto-"undress" on trigger, else offer a button."""
    user_id = message.from_user.id
    photo = message.photo[-1]  # largest available size
    caption = message.caption or ""
    try:
        file = await container.bot.get_file(photo.file_id)
        raw = await container.bot.download_file(file.file_path)
        data = raw.read() if hasattr(raw, "read") else raw
    except Exception:
        logger.exception("Failed to download uploaded photo")
        await message.answer(random.choice(PHOTO_ACK_REPLIES))
        return

    if _undress_trigger(caption, container.settings.undress_trigger):
        await _handle_undress(container, user_id, data)
        return

    if await container.billing.is_age_verified(user_id):
        key = uuid4().hex[:12]
        images.save_upload_bytes(container.settings, user_id, data, key)
        reply_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🔞 Dezbracă-mă", callback_data=f"undress:{key}")]
            ]
        )
        await message.answer("👇", reply_markup=reply_markup)
    else:
        await message.answer(random.choice(PHOTO_ACK_REPLIES))


@router.message(F.voice)
async def on_voice(message: Message, container: Container) -> None:
    """Transcribe an incoming voice note and feed it into the normal chat pipeline."""
    user_id = message.from_user.id
    try:
        file = await container.bot.get_file(message.voice.file_id)
        raw = await container.bot.download_file(file.file_path)
        data = raw.read() if hasattr(raw, "read") else raw
        text = await stt.transcribe(data)
    except Exception:
        logger.exception("STT handler failed")
        text = None
    if not text:
        await message.answer("nu am auzit bine, scrie-mi te rog 😅")
        return
    await message.answer(f"am auzit: {text}")
    now = datetime.now(ZoneInfo(container.settings.timezone))
    await container.db.record_user_message(user_id, text, now.isoformat())
    if container.debouncer is None:
        container.debouncer = Debouncer(container)
    await container.debouncer.enqueue(user_id, text)


@router.callback_query(F.data.startswith("undress:"))
async def on_undress_callback(callback: CallbackQuery, container: Container) -> None:
    user_id = callback.from_user.id
    key = callback.data.split(":", 1)[1]
    path = images.image_path(container.settings, f"{user_id}/uploads/{key}.jpg")
    if not os.path.exists(path):
        await callback.answer("poza a expirat, trimite-o din nou 😅", show_alert=True)
        return
    with open(path, "rb") as f:
        data = f.read()
    await _generate_guarded(
        callback, container, _handle_undress(container, user_id, data), start_text="generez poza... 🔞"
    )


@router.callback_query(F.data.startswith("regen:"))
async def on_regen_callback(callback: CallbackQuery, container: Container) -> None:
    await _generate_guarded(
        callback, container, _regenerate(callback, container, same_prompt=True),
        start_text="generez din nou...",
    )


@router.callback_query(F.data.startswith("pose:"))
async def on_pose_callback(callback: CallbackQuery, container: Container) -> None:
    await _generate_guarded(
        callback, container, _regenerate(callback, container, same_prompt=False),
        start_text="generez altă poză...",
    )
