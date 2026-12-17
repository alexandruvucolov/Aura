"""Main message handler with debouncing, typing simulation and multi-bubble output."""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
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
    PHOTO_ACK_REPLIES,
    SELFIE_REPLIES,
    VOICE_REPLIES,
    build_selfie_prompt,
    build_system_prompt,
    pick,
)
from bot.services import images, llm, media, stt

logger = logging.getLogger(__name__)

router = Router(name="chat")

DEBOUNCE_MIN = 2.0
DEBOUNCE_MAX = 4.0
TYPING_CHAR_SECONDS = 0.05
TYPING_MAX_SECONDS = 4.0
TYPING_MIN_SECONDS = 0.4

# How an uploaded photo is handed to the chat model (see the persona prompts).
PHOTO_NOTE = "[Photo: {description}]"
PHOTO_USAGE_KIND = "photo_vision"

# Emoji are dropped before text-to-speech so she doesn't try to read them out.
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")


class Incoming(str):
    """A buffered inbound message plus how it arrived.

    ``user_text`` is what the user actually typed or said. For a photo that is
    only the caption — the description of the picture is excluded so it can't
    change the chat language or trigger a selfie / voice request.
    """

    user_text: str
    via_voice: bool

    def __new__(cls, text: str, *, user_text: str | None = None, via_voice: bool = False):
        obj = super().__new__(cls, text)
        obj.user_text = text if user_text is None else user_text
        obj.via_voice = via_voice
        return obj


async def _send_bubbles(bot, db, user_id: int, bubbles: list[str]) -> None:
    """Send text bubbles with human-like typing pauses and store them."""
    for bubble in bubbles:
        await bot.send_chat_action(user_id, action="typing")
        pause = min(TYPING_MAX_SECONDS, max(TYPING_MIN_SECONDS, TYPING_CHAR_SECONDS * len(bubble)))
        await asyncio.sleep(pause)
        await bot.send_message(user_id, bubble)
        await db.add_message(user_id, "assistant", bubble)


async def _send_voice(bot, db, user_id: int, text: str, language: str) -> bool:
    """Speak ``text`` as a voice note. Returns False if nothing was sent."""
    spoken = _EMOJI_RE.sub("", text).strip()
    if not spoken:
        return False
    try:
        audio = await media.synthesize_voice(spoken, language=language)
        if audio is None:
            logger.info("VOICE: synthesis unavailable for user %s", user_id)
            return False
        data, extension = audio
        await bot.send_chat_action(user_id, action="record_voice")
        if extension == "ogg":
            await bot.send_voice(user_id, BufferedInputFile(data, filename="voice.ogg"))
        else:
            await bot.send_audio(user_id, BufferedInputFile(data, filename="voice.mp3"))
    except Exception:
        logger.exception("Voice reply failed for user %s", user_id)
        return False
    await db.add_message(user_id, "assistant", text)
    logger.info("VOICE: sent %dB %s to user %s", len(data), extension, user_id)
    return True


def _paywall_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="View Premium 💎", callback_data="open_premium")]]
    )


def _image_buttons(image_id: int) -> InlineKeyboardMarkup:
    """Regenerate / different-pose buttons attached to a generated image."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔄 Regenerate", callback_data=f"regen:{image_id}"),
                InlineKeyboardButton(text="🎭 New pose", callback_data=f"pose:{image_id}"),
            ]
        ]
    )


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


GENERATION_FAILED = "oops, I couldn't make that photo. try again 😔"


async def _generate_billed(
    container: Container,
    user_id: int,
    kind: str,
    generate: Callable[[], Awaitable[bytes | None]],
    *,
    save_kind: str,
    prompt: str | None,
    context: str | None,
    with_buttons: bool = True,
) -> None:
    """Reserve the user's allowance, generate, deliver — refund on any failure.

    The slot/credit is booked *before* the slow (paid) generation so parallel
    requests can't overspend, and released if nothing reaches the user.
    """
    billing = container.billing
    access = await billing.reserve(user_id, kind)
    if not access.allowed:
        await container.bot.send_message(user_id, access.message or "", reply_markup=_paywall_keyboard())
        return
    delivered = False
    try:
        image = await generate()
        if image is None:
            await container.bot.send_message(user_id, GENERATION_FAILED)
            return
        await _save_and_send(
            container, user_id, image, save_kind, prompt, context, with_buttons=with_buttons
        )
        delivered = True
    except Exception:
        logger.exception("%s generation/delivery failed for user %s", save_kind, user_id)
    finally:
        if not delivered:
            await billing.release(user_id, kind, access)


async def _generate_selfie(container: Container, user_id: int, combined: str) -> None:
    prompt = build_selfie_prompt(combined)
    await _generate_billed(
        container, user_id, "sfw",
        lambda: media.generate_selfie(prompt),
        save_kind="sfw", prompt=prompt, context=combined,
    )


async def _regenerate(callback: CallbackQuery, container: Container, *, same_prompt: bool) -> None:
    """Re-generate an image from its stored record (regenerate / different pose).

    Billed exactly like a fresh request — otherwise the buttons would be an
    unlimited free (and expensive) generation loophole.
    """
    user_id = callback.from_user.id
    try:
        image_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        return
    row = await container.db.get_image(image_id)
    if not row or row["user_id"] != user_id or row["kind"] != "sfw":
        await container.bot.send_message(user_id, "I couldn't find that photo.")
        return
    if same_prompt and row["prompt"]:
        prompt = row["prompt"]
    else:
        prompt = build_selfie_prompt(row["context"] or "")
    await _generate_billed(
        container, user_id, "sfw",
        lambda: media.generate_selfie(prompt),
        save_kind="sfw", prompt=prompt, context=row["context"],
    )


ALREADY_GENERATING = "I'm already generating, wait a moment 😅"

# Users currently generating an image — so repeated taps / requests don't
# queue more (paid) FAL jobs in parallel.
_generating: set[int] = set()
# Strong refs to fire-and-forget tasks (asyncio only keeps weak references,
# so an unreferenced task can be garbage-collected mid-flight).
_background: set[asyncio.Task] = set()


def _spawn(coro: Awaitable) -> asyncio.Task:
    task = asyncio.ensure_future(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


async def _run_exclusive(user_id: int, factory: Callable[[], Awaitable[None]]) -> bool:
    """Run ``factory()`` unless the user already has a generation in flight.

    Takes a factory (not a coroutine object) so nothing is created — and left
    un-awaited — when the request is rejected. Returns False if rejected.
    """
    if user_id in _generating:
        return False
    _generating.add(user_id)
    try:
        await factory()
    except Exception:
        logger.exception("Image generation failed for user %s", user_id)
    finally:
        _generating.discard(user_id)
    return True


async def _generate_guarded(
    callback: CallbackQuery,
    factory: Callable[[], Awaitable[None]],
    start_text: str | None = None,
) -> None:
    """Callback-button wrapper around :func:`_run_exclusive`."""
    user_id = callback.from_user.id
    if user_id in _generating:
        await callback.answer(ALREADY_GENERATING, show_alert=True)
        return
    if start_text:
        await callback.answer(start_text)
    else:
        await callback.answer()
    await _run_exclusive(user_id, factory)


class Debouncer:
    """Buffer rapid-fire messages per user and respond once they pause.

    Only the *waiting* phase is cancellable: once a reply has started it runs
    to completion (previously a new message cancelled an in-progress reply —
    losing the text and any paid image being generated). Replies for the same
    user are serialised by a per-user lock.
    """

    def __init__(self, container: Container) -> None:
        self.container = container
        self._buffers: dict[int, list[str]] = {}
        self._timers: dict[int, asyncio.Task] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    async def enqueue(self, user_id: int, text: str) -> None:
        self._buffers.setdefault(user_id, []).append(text)
        timer = self._timers.get(user_id)
        if timer and not timer.done():
            timer.cancel()
        delay = random.uniform(DEBOUNCE_MIN, DEBOUNCE_MAX)
        self._timers[user_id] = asyncio.create_task(self._process_after(user_id, delay))

    async def _process_after(self, user_id: int, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        # Debounce window is over: leave the cancellable slot so messages that
        # arrive during the reply start a new timer instead of cancelling us.
        if self._timers.get(user_id) is asyncio.current_task():
            del self._timers[user_id]
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        async with lock:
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
        settings = container.settings
        combined = "\n".join(texts)
        # What the user actually typed / said (photo descriptions excluded).
        user_text = "\n".join(
            part for part in (getattr(text, "user_text", text) for text in texts) if part
        )
        via_voice = any(getattr(text, "via_voice", False) for text in texts)

        # The language sticks per user: a short "ok" doesn't flip it.
        user_row = await db.get_user(user_id)
        stored_language = (user_row or {}).get("language")
        language = await llm.resolve_language(
            user_text, stored_language, settings.default_language
        )
        if language != stored_language:
            await db.set_language(user_id, language)

        should_selfie = _should_selfie(user_text)
        should_voice = _should_voice(user_text)
        # Natural-language media requests the keyword list misses ("I'd like to
        # hear your voice", "show me what you look like"). Only asked when the
        # cheap keyword check didn't already match.
        if settings.intent_detection and user_text and not (should_selfie or should_voice):
            intent = await llm.detect_intent(user_text)
            should_selfie = bool(intent.get("selfie"))
            should_voice = bool(intent.get("voice"))
        identity_question = any(k in user_text.lower() for k in IDENTITY_KEYWORDS)

        tz = ZoneInfo(container.settings.timezone)
        now = datetime.now(tz)
        elapsed = await container.memory.get_elapsed_since_last(user_id, now)
        facts = await container.memory.retrieve_relevant_facts(user_id, combined)
        system = build_system_prompt(now=now, elapsed_since_last=elapsed, facts=facts, language=language)
        history = await container.memory.get_context_messages(user_id)

        # Media requests use canned in-character teasers (reliable, never
        # censored) instead of the LLM — DeepSeek's filter otherwise refuses
        # ("I can't send pictures / voice"). The photo/audio itself is still
        # generated from the request below.
        if should_voice:
            reply = pick(VOICE_REPLIES, language)
        elif should_selfie:
            reply = pick(SELFIE_REPLIES, language)
        else:
            try:
                reply = await llm.chat(
                    [{"role": "system", "content": system}, *history],
                )
            except Exception:
                logger.exception("LLM chat failed")
                reply = None
            if not reply or llm.is_refusal(reply):
                # DeepSeek's content filter returns empty — or a "I'm just an AI
                # assistant" refusal — for identity/romantic questions. Fall back
                # to a canned in-character answer so Aura never breaks character.
                logger.warning("LLM returned empty/refusal (content filter) — using fallback")
                reply = pick(IDENTITY_REPLIES if identity_question else FALLBACK_REPLIES, language)
        bubbles = llm.split_bubbles(reply) or [reply]

        # 1) The reply itself: a voice note when she was asked for one — or when
        #    the user spoke to her and has voice access — otherwise text bubbles.
        voice_text = " ".join(bubbles)
        voice_access = None
        speak = False
        if should_voice:
            voice_access = await container.billing.check(user_id, "voice")
            speak = voice_access.allowed
        elif (
            via_voice
            and not should_selfie
            and settings.voice_reply_to_voice
            and len(voice_text) <= settings.voice_reply_max_chars
        ):
            speak = (await container.billing.check(user_id, "voice")).allowed
        if not (speak and await _send_voice(bot, db, user_id, voice_text, language)):
            # No voice access, or TTS failed: the user still gets the answer as text.
            await _send_bubbles(bot, db, user_id, bubbles)
        if voice_access is not None and not voice_access.allowed:
            await bot.send_message(
                user_id, voice_access.message or "", reply_markup=_paywall_keyboard()
            )

        # 2) Then the optional selfie as a follow-up.
        if should_selfie:
            if user_id in _generating:
                await bot.send_message(user_id, ALREADY_GENERATING)
            else:
                # Quick read-only check so the paywall shows immediately; the
                # authoritative atomic reserve happens inside the job.
                access = await container.billing.check(user_id, "sfw")
                if not access.allowed:
                    await bot.send_message(user_id, access.message or "", reply_markup=_paywall_keyboard())
                else:
                    # Generation runs in the background so the chat keeps flowing.
                    _spawn(_run_exclusive(
                        user_id,
                        lambda: _generate_selfie(container, user_id, user_text),
                    ))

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
    """Look at an uploaded photo and react to what is actually in it.

    A vision model describes the picture; the description goes through the
    normal chat pipeline so Aura answers in character. Capped per user per day
    (it is a paid call); past the cap, or if vision fails, she sends a short
    canned reaction instead.
    """
    user_id = message.from_user.id
    settings = container.settings
    db = container.db
    caption = (message.caption or "").strip()
    now = datetime.now(ZoneInfo(settings.timezone))
    day = now.strftime("%Y-%m-%d")

    description = None
    if (
        settings.vision_enabled
        and await db.get_usage(user_id, PHOTO_USAGE_KIND, day) < settings.photo_vision_daily_limit
    ):
        try:
            # ~800px is plenty for a description and keeps the upload small.
            size = next(
                (p for p in reversed(message.photo) if max(p.width, p.height) <= 800),
                message.photo[-1],
            )
            file = await container.bot.get_file(size.file_id)
            raw = await container.bot.download_file(file.file_path)
            data = raw.read() if hasattr(raw, "read") else raw
            description = await llm.describe_image(data)
        except Exception:
            logger.exception("Photo handler failed for user %s", user_id)
        if description:
            await db.increment_usage(user_id, PHOTO_USAGE_KIND, day)

    if not description:
        user = await db.get_user(user_id)
        language = (user or {}).get("language") or settings.default_language
        await message.answer(pick(PHOTO_ACK_REPLIES, language))
        return

    note = PHOTO_NOTE.format(description=description)
    text = f"{note}\n{caption}" if caption else note
    await db.record_user_message(user_id, text, now.isoformat())
    if container.debouncer is None:
        container.debouncer = Debouncer(container)
    await container.debouncer.enqueue(user_id, Incoming(text, user_text=caption))


@router.message(F.voice)
async def on_voice(message: Message, container: Container) -> None:
    """Transcribe an incoming voice note and feed it into the normal chat pipeline."""
    user_id = message.from_user.id
    # Whisper costs per minute — skip long notes before we even download them.
    if (message.voice.duration or 0) > container.settings.stt_max_seconds:
        await message.answer(
            f"my voice is metered... keep it under {container.settings.stt_max_seconds}s 😅"
        )
        return
    try:
        file = await container.bot.get_file(message.voice.file_id)
        raw = await container.bot.download_file(file.file_path)
        data = raw.read() if hasattr(raw, "read") else raw
        text = await stt.transcribe(data)
    except Exception:
        logger.exception("STT handler failed")
        text = None
    if not text:
        await message.answer("I didn't hear that well — please write it to me 😅")
        return
    now = datetime.now(ZoneInfo(container.settings.timezone))
    await container.db.record_user_message(user_id, text, now.isoformat())
    if container.debouncer is None:
        container.debouncer = Debouncer(container)
    # Marked as spoken so she can answer with a voice note of her own.
    await container.debouncer.enqueue(user_id, Incoming(text, via_voice=True))


@router.callback_query(F.data.startswith("regen:"))
async def on_regen_callback(callback: CallbackQuery, container: Container) -> None:
    await _generate_guarded(
        callback, lambda: _regenerate(callback, container, same_prompt=True),
        start_text="generating again...",
    )


@router.callback_query(F.data.startswith("pose:"))
async def on_pose_callback(callback: CallbackQuery, container: Container) -> None:
    await _generate_guarded(
        callback, lambda: _regenerate(callback, container, same_prompt=False),
        start_text="generating a new pose...",
    )
