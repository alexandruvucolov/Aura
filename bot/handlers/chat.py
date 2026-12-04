"""Main message handler with debouncing, typing simulation and multi-bubble output."""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.container import Container
from bot.persona import (
    FALLBACK_REPLIES,
    IDENTITY_REPLIES,
    NSFW_CANNED_REPLIES,
    SELFIE_REPLIES,
    VOICE_REPLIES,
    build_selfie_prompt,
    build_system_prompt,
)
from bot.services import llm, media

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
                reply = await llm.chat(
                    [{"role": "system", "content": system}, *history]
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
                image = await media.generate_selfie(
                    build_selfie_prompt(combined, nsfw=nsfw_request),
                    use_nsfw_lora=nsfw_request,
                )
                if image is not None:
                    await bot.send_chat_action(user_id, action="upload_photo")
                    await bot.send_photo(
                        user_id, BufferedInputFile(image, filename="selfie.jpg"),
                    )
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


REFERENCE_PATH = "/tmp/aura_reference.jpg"


@router.message(F.photo)
async def on_photo(message: Message, container: Container) -> None:
    """Save a forwarded photo as the face reference for consistent generations."""
    try:
        photo = message.photo[-1]  # largest resolution
        file = await container.bot.get_file(photo.file_id)
        await container.bot.download(file, destination=REFERENCE_PATH)
        await message.answer("am salvat poza asta ca referinta pentru fata ✓")
    except Exception:
        logger.exception("Failed to save reference photo")
        await message.answer("nu am reusit sa salvez poza, incearca din nou")
