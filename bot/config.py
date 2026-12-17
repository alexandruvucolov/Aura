"""Typed environment settings loaded from the environment / `.env` file."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Required
    bot_token: str
    openrouter_api_key: str

    # OpenRouter
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "mistralai/mistral-small-24b-instruct-2501"
    summary_model: str = "openai/gpt-4o-mini"

    # Database
    database_url: str = "sqlite+aiosqlite:///./companion.db"

    # Persona / behaviour
    timezone: str = "Europe/Bucharest"
    checkin_min_hours: int = 18
    checkin_max_hours: int = 36
    checkin_day_start: int = 9
    checkin_day_end: int = 22
    daily_stats_hour: int = 9  # hour (bot timezone) for the daily owner summary

    # Optional Phase 4 keys
    elevenlabs_api_key: str | None = None
    elevenlabs_voice_id: str | None = None  # Romanian voice (default / fallback)
    elevenlabs_voice_id_ru: str | None = None  # Russian voice (optional)
    elevenlabs_voice_id_en: str | None = None  # English voice (optional)
    fal_key: str | None = None

    # TTS / voice
    tts_provider: str = "edge"  # "edge" (free, native Romanian) or "elevenlabs"
    edge_voice: str = "ro-RO-AlinaNeural"
    edge_voice_ru: str = "ru-RU-SvetlanaNeural"
    edge_voice_en: str = "en-US-JennyNeural"

    # Language routing: "ro" (Romanian) is the default; Russian speakers get
    # Russian, and everything else falls back to English.
    default_language: str = "ro"
    # Model that classifies the message language. Kept separate from
    # SUMMARY_MODEL: small creative models misread Romanian typed without diacritics.
    language_model: str = "openai/gpt-4o-mini"

    # Long-term memory (semantic fact recall)
    memory_embeddings: bool = True  # rank facts by meaning; False = keyword overlap only
    embedding_model: str = "openai/text-embedding-3-small"
    embedding_dimensions: int = 256
    fact_duplicate_similarity: float = 0.85  # skip new facts this close to a stored one

    # Photo understanding (vision)
    vision_enabled: bool = True
    vision_model: str = "openai/gpt-4o-mini"
    photo_vision_daily_limit: int = 20  # photos Aura looks at per user per day

    # Answer a voice note with a voice note (users with voice access only)
    voice_reply_to_voice: bool = True
    voice_reply_max_chars: int = 500  # longer replies are sent as text

    # FAL image generation (selfies)
    fal_model: str = "openai/gpt-image-2"
    fal_lora_url: str | None = None
    fal_lora_scale: float = 1.0
    fal_quality: str = "low"  # GPT Image quality: low / medium / high / auto
    reference_image_url: str | None = None  # face reference for GPT Image selfies

    # Billing / monetization (Telegram Stars)
    owner_id: int | None = None  # full access for testing
    premium_stars: int = 300  # Premium, 30 days
    super_premium_stars: int = 900  # Super Premium, 30 days
    sfw_free_daily_limit: int = 1  # free-trial SFW selfies per day
    premium_sfw_daily_limit: int = 3  # SFW selfies/day for Premium
    super_sfw_daily_limit: int = 5  # SFW selfies/day for Super Premium
    subscription_days: int = 30

    # Understand natural media requests ("I'd like to hear your voice") via the
    # LLM, in addition to the fixed trigger phrases. Gating still applies.
    intent_detection: bool = True

    # Speech-to-text (incoming voice notes)
    stt_enabled: bool = True  # transcribe voice notes into text
    stt_model: str = "openai/whisper-1"  # OpenRouter transcription model
    stt_max_seconds: int = 60  # ignore (no transcription cost) longer voice notes

    # Image gallery
    images_dir: str = "media"  # where generated images are stored (gitignored)

    # Referrals (t.me/<bot_username>?start=ref_<user_id>)
    bot_username: str | None = None  # bot username for referral links
    referral_reward_days: int = 0  # Premium days granted per invite (0 = disabled)

    # Telegram Mini App
    miniapp_url: str | None = None  # HTTPS URL of the Mini App (web_app button)

    @property
    def db_path(self) -> str:
        """Extract the plain SQLite file path from the SQLAlchemy-style URL."""
        prefix = "sqlite+aiosqlite:///"
        if self.database_url.startswith(prefix):
            return self.database_url[len(prefix):]
        return self.database_url


@lru_cache
def get_settings() -> Settings:
    return Settings()
