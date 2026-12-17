"""Optional media: TTS voice notes (Edge TTS / ElevenLabs) and FAL selfies.

Everything degrades gracefully: when a provider is unavailable the functions
return ``None`` and the chat handler falls back to text.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile

import httpx

from bot.config import get_settings

logger = logging.getLogger(__name__)

ELEVENLABS_TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech"


def _elevenlabs_voice_for(settings, language: str) -> str | None:
    """Pick the ElevenLabs voice for a language (falls back to the RO voice)."""
    if language == "ru":
        return settings.elevenlabs_voice_id_ru or settings.elevenlabs_voice_id
    if language == "en":
        return settings.elevenlabs_voice_id_en or settings.elevenlabs_voice_id
    return settings.elevenlabs_voice_id


def _edge_voice_for(settings, language: str) -> str:
    """Pick the Edge TTS voice for a language."""
    if language == "ru":
        return settings.edge_voice_ru
    if language == "en":
        return settings.edge_voice_en
    return settings.edge_voice


async def synthesize_voice(text: str, language: str = "ro") -> tuple[bytes, str] | None:
    """Return ``(audio_bytes, extension)`` or ``None`` if unavailable.

    Uses Edge TTS (free) or ElevenLabs depending on ``TTS_PROVIDER``, picking a
    voice that matches ``language`` ("ro", "ru" or "en"). Converts MP3 →
    Ogg/Opus via ``ffmpeg`` when available so the result plays as a real
    Telegram voice note; otherwise returns ``mp3``.
    """
    settings = get_settings()
    logger.info(
        "TTS start: provider=%s language=%s text_len=%d",
        settings.tts_provider, language, len(text),
    )
    if settings.tts_provider == "elevenlabs":
        mp3 = await _elevenlabs_tts(text, settings, _elevenlabs_voice_for(settings, language))
    else:
        mp3 = await _edge_tts(text, _edge_voice_for(settings, language))
    logger.info("TTS mp3 result: %s", "None/empty" if not mp3 else f"{len(mp3)}B")
    if not mp3:
        return None

    if shutil.which("ffmpeg"):
        try:
            ogg = await _mp3_to_ogg(mp3)
            if ogg:
                logger.info("TTS converted to ogg: %dB", len(ogg))
                return ogg, "ogg"
        except Exception:
            logger.exception("ffmpeg MP3 → Ogg conversion failed")
    logger.info("TTS returning mp3 fallback: %dB", len(mp3))
    return mp3, "mp3"


async def _elevenlabs_tts(text: str, settings, voice_id: str | None = None) -> bytes | None:
    voice_id = voice_id or settings.elevenlabs_voice_id
    if not settings.elevenlabs_api_key or not voice_id:
        return None
    url = f"{ELEVENLABS_TTS_URL}/{voice_id}"
    headers = {"xi-api-key": settings.elevenlabs_api_key}
    payload = {"text": text, "model_id": "eleven_multilingual_v2"}
    params = {"output_format": "mp3_44100_128"}
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(url, json=payload, headers=headers, params=params)
            response.raise_for_status()
            return response.content
    except Exception:
        logger.exception("ElevenLabs TTS failed")
        return None


async def _edge_tts(text: str, voice: str) -> bytes | None:
    try:
        import edge_tts

        communicate = edge_tts.Communicate(text, voice)
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                chunks.append(chunk["data"])
        return b"".join(chunks)
    except Exception:
        logger.exception("Edge TTS failed")
        return None


async def _mp3_to_ogg(mp3: bytes) -> bytes | None:
    with tempfile.NamedTemporaryFile(suffix=".mp3") as source, tempfile.NamedTemporaryFile(
        suffix=".ogg"
    ) as destination:
        source.write(mp3)
        source.flush()
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-i",
            source.name,
            "-c:a",
            "libopus",
            "-b:a",
            "64k",
            destination.name,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0:
            logger.warning("ffmpeg failed (%s): %s", proc.returncode, stderr.decode(errors="replace")[:200])
            return None
        destination.seek(0)
        return destination.read()


async def generate_gpt_image(
    prompt: str,
    *,
    reference_url: str | None = None,
    quality: str = "low",
) -> bytes | None:
    """Generate a portrait via OpenAI GPT Image (FAL) with optional face reference."""
    settings = get_settings()
    if not settings.fal_key:
        return None
    model = "openai/gpt-image-2/edit" if reference_url else "openai/gpt-image-2"
    url = f"https://fal.run/{model}"
    headers = {"Authorization": f"Key {settings.fal_key}"}
    payload = {"prompt": prompt, "image_size": "portrait_4_3", "num_images": 1, "quality": quality}
    if reference_url:
        payload["image_urls"] = [reference_url]
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            image = await client.get(data["images"][0]["url"])
            image.raise_for_status()
            return image.content
    except Exception:
        logger.exception("GPT Image generation failed")
        return None


async def generate_selfie(prompt: str) -> bytes | None:
    """Generate an SFW selfie via GPT Image (FAL) with the reference face."""
    settings = get_settings()
    return await generate_gpt_image(
        prompt,
        reference_url=settings.reference_image_url,
        quality=settings.fal_quality or "low",
    )
