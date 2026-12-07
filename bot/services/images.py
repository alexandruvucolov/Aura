"""Image storage: persist generated images to disk for the gallery."""

from __future__ import annotations

import os
from uuid import uuid4

from bot.config import Settings


def _ext(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    return ".jpg"


def save_image_bytes(settings: Settings, user_id: int, data: bytes) -> str:
    """Write image bytes to the per-user media dir; return the relative path."""
    base = os.path.join(settings.images_dir, str(user_id))
    os.makedirs(base, exist_ok=True)
    rel = os.path.join(str(user_id), f"{uuid4().hex}{_ext(data)}")
    with open(os.path.join(settings.images_dir, rel), "wb") as f:
        f.write(data)
    return rel


def image_path(settings: Settings, rel: str) -> str:
    """Resolve a stored relative path to an absolute filesystem path."""
    return os.path.join(settings.images_dir, rel)


def save_upload_bytes(settings: Settings, user_id: int, data: bytes, key: str) -> str:
    """Save an uploaded (source) photo keyed by a short id; return the relative path."""
    base = os.path.join(settings.images_dir, str(user_id), "uploads")
    os.makedirs(base, exist_ok=True)
    rel = os.path.join(str(user_id), "uploads", f"{key}.jpg")
    with open(os.path.join(settings.images_dir, rel), "wb") as f:
        f.write(data)
    return rel
