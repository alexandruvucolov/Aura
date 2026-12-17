# Archived copy — NOT connected to the project.
# Source: https://github.com/alexandruvucolov/Aura/blob/8c385e4/bot/userbot.py
# Last state before removal commit 2ba7a7d (2026-12-07 "Remove userbot (Telethon) — bot API only").
# Kept here purely for reference. It is not imported by the bot, not in requirements.txt,
# and not wired into bot/config.py.

"""Userbot: runs Aura on a real Telegram account via Telethon (no "bot" badge)."""

from __future__ import annotations

import asyncio
import logging
import os
import random
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

from telethon import TelegramClient, events
from telethon.tl.functions.messages import SetTypingRequest

from bot.config import get_settings
from bot.db.database import Database
from bot.handlers.chat import _is_nsfw_request, _should_selfie, _should_voice
from bot.persona import build_selfie_prompt, build_system_prompt
from bot.services import llm, media
from bot.services.memory import MemoryService

logger = logging.getLogger(__name__)

DEBOUNCE_MIN = 2.0
DEBOUNCE_MAX = 4.0
TYPING_CHAR_SECONDS = 0.05
TYPING_MAX_SECONDS = 4.0
TYPING_MIN_SECONDS = 0.4


class Userbot:
    def __init__(self, settings, db, memory) -> None:
        self.settings = settings
        self.db = db
        self.memory = memory
        self.client = TelegramClient(
            settings.userbot_session,
            settings.userbot_api_id,
            settings.userbot_api_hash,
        )
        self._buffers: dict[int, list[str]] = {}
        self._tasks: dict[int, asyncio.Task] = {}
        self._entities: dict[int, object] = {}

    async def start(self) -> None:
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise RuntimeError("Userbot is not authorized. Run the login flow first.")
        self.client.add_event_handler(self._on_message, events.NewMessage(incoming=True))
        me = await self.client.get_me()
        logger.info("Userbot running as %s %s (@%s)", me.first_name, me.last_name, me.username)
        print(f"Userbot running as {me.first_name} {me.last_name or ''} (@{me.username or 'no-username'})")
        await self.client.run_until_disconnected()

    async def _on_message(self, event) -> None:
        if not event.message.text or event.message.text.startswith("/"):
            return
        user_id = event.sender_id
        entity = event.input_sender or event.sender or user_id
        text = event.message.text
        now = datetime.now(ZoneInfo(self.settings.timezone))
        await self.db.record_user_message(user_id, text, now.isoformat())
        await self._enqueue(user_id, entity, text)

    async def _enqueue(self, user_id: int, entity, text: str) -> None:
        self._entities[user_id] = entity
        self._buffers.setdefault(user_id, []).append(text)
        existing = self._tasks.get(user_id)
        if existing and not existing.done():
            existing.cancel()
        delay = random.uniform(DEBOUNCE_MIN, DEBOUNCE_MAX)
        self._tasks[user_id] = asyncio.create_task(self._process(user_id, delay))

    async def _process(self, user_id: int, delay: float) -> None:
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
            logger.exception("Userbot failed to respond to %s", user_id)

    async def _respond(self, user_id: int, texts: list[str]) -> None:
        entity = self._entities.get(user_id, user_id)
        combined = "\n".join(texts)
        tz = ZoneInfo(self.settings.timezone)
        now = datetime.now(tz)
        elapsed = await self.memory.get_elapsed_since_last(user_id, now)
        facts = await self.memory.retrieve_relevant_facts(user_id, combined)
        system = build_system_prompt(now=now, elapsed_since_last=elapsed, facts=facts)
        history = await self.memory.get_context_messages(user_id)

        reply = await llm.chat([{"role": "system", "content": system}, *history])
        if not reply:
            return
        bubbles = llm.split_bubbles(reply) or [reply]

        for bubble in bubbles:
            await self._typing(entity)
            pause = min(TYPING_MAX_SECONDS, max(TYPING_MIN_SECONDS, TYPING_CHAR_SECONDS * len(bubble)))
            await asyncio.sleep(pause)
            await self.client.send_message(entity, bubble)
            await self.db.add_message(user_id, "assistant", bubble)

        # Optional selfie / picture
        if _should_selfie(combined):
            nsfw = _is_nsfw_request(combined, self.settings.nsfw_trigger)
            image = await media.generate_selfie(
                build_selfie_prompt(combined, nsfw=nsfw),
                use_nsfw_lora=nsfw,
            )
            if image is not None:
                await self._typing(entity, "upload_photo")
                with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
                    f.write(image)
                    path = f.name
                try:
                    await self.client.send_file(entity, path, caption=bubbles[0] if bubbles else None)
                finally:
                    os.unlink(path)
                await self.db.add_message(user_id, "assistant", f"[selfie] {bubbles[0] if bubbles else ''}")

        # Optional voice note
        if _should_voice(combined):
            audio = await media.synthesize_voice(bubbles[0])
            logger.info("VOICE handler: audio=%s", "None" if audio is None else f"{len(audio[0])}B {audio[1]}")
            if audio is not None:
                data, ext = audio
                await self._typing(entity, "record_voice")
                with tempfile.NamedTemporaryFile(suffix="." + ext, delete=False) as f:
                    f.write(data)
                    path = f.name
                try:
                    await self.client.send_file(entity, path, voice_note=(ext == "ogg"))
                finally:
                    os.unlink(path)
                await self.db.add_message(user_id, "assistant", f"[voice note] {bubbles[0]}")
                logger.info("VOICE handler: sent OK")

        await self.db.set_last_interaction(user_id, now.isoformat())
        await self.memory.maybe_extract_facts(user_id)

    async def _typing(self, peer, action: str = "typing") -> None:
        try:
            await self.client(SetTypingRequest(peer, action))
        except Exception:
            pass

    async def send_message(self, peer, text: str) -> None:
        await self.client.send_message(peer, text)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = get_settings()
    db = Database(settings.db_path)
    await db.connect()
    memory = MemoryService(db)
    userbot = Userbot(settings, db, memory)
    try:
        await userbot.start()
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
