"""Speech-to-text: transcribe incoming Telegram voice notes via OpenRouter Whisper."""

from __future__ import annotations

import asyncio
import logging
import tempfile

from bot.config import get_settings
from bot.services import llm

logger = logging.getLogger(__name__)


async def _ogg_to_wav(data: bytes) -> bytes | None:
    """Convert an OGG/Opus voice note to 16 kHz mono WAV (Whisper-friendly)."""
    with tempfile.NamedTemporaryFile(suffix=".ogg") as src, tempfile.NamedTemporaryFile(
        suffix=".wav"
    ) as dst:
        src.write(data)
        src.flush()
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-i",
            src.name,
            "-ac",
            "1",
            "-ar",
            "16000",
            dst.name,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0:
            logger.warning(
                "ffmpeg ogg→wav failed: %s", stderr.decode(errors="replace")[:200]
            )
            return None
        dst.seek(0)
        return dst.read()


async def transcribe(data: bytes, filename: str = "voice.ogg") -> str | None:
    """Transcribe audio bytes to text. Returns ``None`` on any failure."""
    settings = get_settings()
    if not settings.stt_enabled or not settings.openrouter_api_key:
        return None
    wav = await _ogg_to_wav(data)
    if wav is None:
        return None
    try:
        client = llm.get_client()
        response = await client.audio.transcriptions.create(
            model=settings.stt_model,
            file=(filename, wav, "audio/wav"),
        )
        text = (response.text or "").strip()
        return text or None
    except Exception:
        logger.exception("STT transcription failed")
        return None
