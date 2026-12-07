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
    allow_unfiltered: bool = False
    checkin_min_hours: int = 18
    checkin_max_hours: int = 36
    checkin_day_start: int = 9
    checkin_day_end: int = 22

    # Optional Phase 4 keys
    elevenlabs_api_key: str | None = None
    elevenlabs_voice_id: str | None = None
    fal_key: str | None = None

    # TTS / voice
    tts_provider: str = "edge"  # "edge" (free, native Romanian) or "elevenlabs"
    edge_voice: str = "ro-RO-AlinaNeural"

    # FAL image generation (selfies)
    fal_model: str = "openai/gpt-image-2"
    fal_lora_url: str | None = None
    fal_lora_scale: float = 1.0
    fal_quality: str = "low"  # GPT Image quality: low / medium / high / auto
    reference_image_url: str | None = None  # face reference for GPT Image selfies
    nsfw_trigger: str = "goala"  # comma-separated trigger words for NSFW selfies
    selfie_nsfw_prompt: str = ""  # NSFW prompt suffix (filled by you)

    # Userbot (Telethon - real Telegram account)
    userbot_api_id: int | None = None
    userbot_api_hash: str | None = None
    userbot_phone: str | None = None
    userbot_session: str = "userbot_session"

    # RunPod (self-hosted image generation)
    runpod_api_key: str | None = None
    runpod_comfyui_url: str | None = None
    runpod_comfyui_password: str | None = None
    runpod_serverless_endpoint: str | None = None
    nsfw_checkpoint: str = "RealVisXL_V5.0_fp16.safetensors"  # primary NSFW SDXL model
    nsfw_checkpoint_fallback: str = "JuggernautXL_V9.safetensors"  # used if the primary fails
    pose_reference_dir: str = "pose_refs"  # dir with full-body pose photos for ControlNet OpenPose
    controlnet_enabled: bool = False  # OpenPose ControlNet (experimental; off by default)

    # Billing / monetization (Telegram Stars)
    owner_id: int | None = None  # full access for testing
    premium_stars: int = 300  # Premium, 30 days
    super_premium_stars: int = 900  # Super Premium, 30 days
    nsfw_pack_stars: int = 400  # 5 extra NSFW images
    nsfw_pack_size: int = 5
    nsfw_extra_stars: int = 80  # 1 extra NSFW image
    sfw_free_daily_limit: int = 1  # free-trial SFW selfies per day
    premium_sfw_daily_limit: int = 3  # SFW selfies/day for Premium
    super_sfw_daily_limit: int = 5  # SFW selfies/day for Super Premium
    super_nsfw_daily_limit: int = 5  # NSFW images/day for Super Premium
    subscription_days: int = 30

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
