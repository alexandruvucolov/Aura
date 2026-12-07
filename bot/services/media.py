"""Optional media: TTS voice notes (Edge TTS / ElevenLabs) and FAL Flux selfies.

Everything degrades gracefully: when a provider is unavailable the functions
return ``None`` and the chat handler falls back to text.
"""

from __future__ import annotations

import asyncio
import base64
import glob
import logging
import os
import random
import shutil
import subprocess
import tempfile

import httpx

from bot.config import get_settings

logger = logging.getLogger(__name__)

ELEVENLABS_TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech"

REFERENCE_PATH = "/tmp/aura_reference.jpg"


async def ensure_reference_image() -> None:
    """Download the fixed reference face (Aura's face) to REFERENCE_PATH.

    Always overwrites from REFERENCE_IMAGE_URL so a stale local file (e.g. an old
    user upload) can never leak into a face swap — the face is always the one
    configured in the environment.
    """
    url = get_settings().reference_image_url
    if not url:
        logger.warning("No REFERENCE_IMAGE_URL configured; face swap will be skipped")
        return
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(url)
            response.raise_for_status()
            with open(REFERENCE_PATH, "wb") as f:
                f.write(response.content)
        logger.info("Downloaded reference face image (%d bytes)", len(response.content))
    except Exception:
        logger.exception("Failed to download reference face image")


async def synthesize_voice(text: str) -> tuple[bytes, str] | None:
    """Return ``(audio_bytes, extension)`` or ``None`` if unavailable.

    Uses Edge TTS (free, native Romanian) or ElevenLabs depending on
    ``TTS_PROVIDER``. Converts MP3 → Ogg/Opus via ``ffmpeg`` when available so
    the result plays as a real Telegram voice note; otherwise returns ``mp3``.
    """
    settings = get_settings()
    logger.info("TTS start: provider=%s text_len=%d", settings.tts_provider, len(text))
    if settings.tts_provider == "elevenlabs":
        mp3 = await _elevenlabs_tts(text, settings)
    else:
        mp3 = await _edge_tts(text, settings.edge_voice)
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


async def _elevenlabs_tts(text: str, settings) -> bytes | None:
    if not settings.elevenlabs_api_key or not settings.elevenlabs_voice_id:
        return None
    url = f"{ELEVENLABS_TTS_URL}/{settings.elevenlabs_voice_id}"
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


async def generate_comfyui(
    prompt: str,
    *,
    use_nsfw_lora: bool = False,
    negative: str = "",
    width: int = 832,
    height: int = 1216,
    steps: int = 35,
    cfg: float = 5.0,
) -> bytes | None:
    """Generate an image via a self-hosted ComfyUI (RunPod), uncensored."""
    settings = get_settings()
    if not settings.runpod_comfyui_url:
        return None
    url = settings.runpod_comfyui_url.rstrip("/")
    headers = {"Authorization": "Bearer " + (settings.runpod_comfyui_password or "")}
    neg = negative or "deformed, bad anatomy, extra limbs, extra fingers, disfigured, cartoon, anime, 3d render, blurry, low quality, worst quality, clothed, wearing clothes, bra, underwear, bikini, pasties, censored, mosaic, close-up, cropped, upper body, half body, torso, headshot, from waist up, cowboy shot, medium shot, legs cut off, body part closeup"

    workflow = {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "JuggernautXL_V9.safetensors"}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": neg, "clip": ["4", 1]}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "3": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0], "seed": random.randint(0, 2147483647), "steps": steps, "cfg": cfg, "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "aura", "images": ["8", 0]}},
    }

    if use_nsfw_lora:
        workflow["10"] = {"class_type": "LoraLoader", "inputs": {"lora_name": "Loras-000007.safetensors", "strength_model": 1.3, "strength_clip": 1.0, "model": ["4", 0], "clip": ["4", 1]}}
        workflow["3"]["inputs"]["model"] = ["10", 0]
        workflow["6"]["inputs"]["clip"] = ["10", 1]
        workflow["7"]["inputs"]["clip"] = ["10", 1]

    async with httpx.AsyncClient(timeout=120) as client:
        try:
            r = await client.post(url + "/prompt", json={"prompt": workflow}, headers=headers)
            r.raise_for_status()
            pid = r.json().get("prompt_id")
        except Exception:
            logger.exception("ComfyUI submit failed")
            return None
        if not pid:
            return None
        for _ in range(200):
            await asyncio.sleep(2)
            try:
                r2 = await client.get(url + "/history/" + pid, headers=headers)
                h = r2.json().get(pid)
            except Exception:
                continue
            if h:
                if h.get("status", {}).get("status_str") == "error":
                    return None
                images = h.get("outputs", {}).get("9", {}).get("images", [])
                if images:
                    img = images[0]
                    try:
                        r3 = await client.get(
                            url + "/view?filename=" + img["filename"]
                            + "&subfolder=" + img.get("subfolder", "") + "&type=output",
                            headers=headers,
                        )
                        r3.raise_for_status()
                        return r3.content
                    except Exception:
                        logger.exception("ComfyUI image download failed")
                        return None
    return None


async def generate_comfyui_faceid(
    prompt: str,
    *,
    negative: str = "",
    width: int = 640,
    height: int = 1536,
    steps: int = 30,
    cfg: float = 7.0,
) -> bytes | None:
    """Generate via ComfyUI + IP-Adapter FaceID using the reference face (uncensored)."""
    settings = get_settings()
    if not settings.runpod_comfyui_url:
        return None
    url = settings.runpod_comfyui_url.rstrip("/")
    headers = {"Authorization": "Bearer " + (settings.runpod_comfyui_password or "")}
    neg = negative or "deformed, bad anatomy, extra limbs, extra fingers, disfigured, cartoon, anime, 3d render, blurry, low quality, worst quality, clothed, wearing clothes, bra, underwear, bikini, pasties, censored, mosaic, close-up, cropped, upper body, half body, torso, headshot, from waist up"

    workflow = {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "JuggernautXL_V9.safetensors"}},
        "1": {"class_type": "LoadImage", "inputs": {"image": "aura_reference.jpg"}},
        "14": {"class_type": "LoraLoader", "inputs": {"lora_name": "Loras-000007.safetensors", "strength_model": 1.3, "strength_clip": 1.0, "model": ["4", 0], "clip": ["4", 1]}},
        "11": {"class_type": "IPAdapterUnifiedLoaderFaceID", "inputs": {"model": ["14", 0], "preset": "FACEID PLUS V2", "lora_strength": 0.6, "provider": "CUDA"}},
        "12": {"class_type": "IPAdapterInsightFaceLoader", "inputs": {"provider": "CUDA", "model_name": "buffalo_l"}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["14", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": neg, "clip": ["14", 1]}},
        "13": {"class_type": "IPAdapterFaceID", "inputs": {"model": ["11", 0], "ipadapter": ["11", 1], "image": ["1", 0], "insightface": ["12", 0], "weight": 0.6, "weight_faceidv2": 0.6, "weight_type": "linear", "combine_embeds": "concat", "start_at": 0.0, "end_at": 0.6, "embeds_scaling": "V only"}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "3": {"class_type": "KSampler", "inputs": {"model": ["13", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0], "seed": random.randint(0, 2147483647), "steps": steps, "cfg": cfg, "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "aura_faceid", "images": ["8", 0]}},
    }

    async with httpx.AsyncClient(timeout=120) as client:
        try:
            r = await client.post(url + "/prompt", json={"prompt": workflow}, headers=headers)
            r.raise_for_status()
            pid = r.json().get("prompt_id")
        except Exception:
            logger.exception("ComfyUI FaceID submit failed")
            return None
        if not pid:
            return None
        for _ in range(200):
            await asyncio.sleep(2)
            try:
                r2 = await client.get(url + "/history/" + pid, headers=headers)
                h = r2.json().get(pid)
            except Exception:
                continue
            if h:
                if h.get("status", {}).get("status_str") == "error":
                    return None
                images = h.get("outputs", {}).get("9", {}).get("images", [])
                if images:
                    img = images[0]
                    try:
                        r3 = await client.get(
                            url + "/view?filename=" + img["filename"]
                            + "&subfolder=" + img.get("subfolder", "") + "&type=output",
                            headers=headers,
                        )
                        r3.raise_for_status()
                        return r3.content
                    except Exception:
                        logger.exception("ComfyUI FaceID image download failed")
                        return None
    return None


def _random_pose_image(settings) -> bytes | None:
    """Return a random full-body pose reference photo (used with ControlNet
    OpenPose), or ``None`` if no pose images are configured/available."""
    if not settings.pose_reference_dir or not os.path.isdir(settings.pose_reference_dir):
        return None
    files = sorted(
        p for p in glob.glob(os.path.join(settings.pose_reference_dir, "*"))
        if p.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
    )
    if not files:
        return None
    with open(random.choice(files), "rb") as f:
        return f.read()


async def generate_comfyui_serverless(
    prompt: str,
    *,
    width: int = 768,
    height: int = 1024,
    steps: int = 35,
    cfg: float = 5.0,
) -> bytes | None:
    """Generate via RunPod serverless (SDXL checkpoint + ReActor face swap).

    Tries the primary checkpoint first and falls back to the secondary one if
    the job fails (e.g. the primary checkpoint isn't present on the volume).
    """
    settings = get_settings()
    if not settings.runpod_serverless_endpoint or not settings.runpod_api_key:
        return None
    endpoint = settings.runpod_serverless_endpoint
    headers = {"Authorization": "Bearer " + settings.runpod_api_key, "Content-Type": "application/json"}
    neg = "bad-hands-5, deformed, bad anatomy, extra limbs, extra fingers, missing fingers, fused fingers, deformed hands, bad hands, deformed feet, bad feet, missing feet, disfigured, cartoon, anime, 3d render, blurry, low quality, worst quality, clothed, wearing clothes, bra, underwear, bikini, pasties, censored, mosaic, close-up, cropped, face closeup, headshot, legs cut off, body part closeup, out of frame, border, edge"

    await ensure_reference_image()

    pose_bytes = _random_pose_image(settings) if settings.controlnet_enabled else None

    images_input = []
    if os.path.exists(REFERENCE_PATH):
        with open(REFERENCE_PATH, "rb") as f:
            images_input = [{"name": "aura_reference.jpg", "image": base64.b64encode(f.read()).decode()}]
    if pose_bytes:
        images_input.append({"name": "pose_ref.png", "image": base64.b64encode(pose_bytes).decode()})

    def build_workflow(ckpt_name: str) -> dict:
        wf: dict = {
            "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt_name}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
            "7": {"class_type": "CLIPTextEncode", "inputs": {"text": neg, "clip": ["4", 1]}},
            "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
            "1": {"class_type": "LoadImage", "inputs": {"image": "aura_reference.jpg"}},
            "10": {"class_type": "ReActorFaceSwap", "inputs": {"enabled": True, "input_image": ["8", 0], "source_image": ["1", 0], "swap_model": "inswapper_128.onnx", "facedetection": "retinaface_resnet50", "face_restore_model": "none", "face_restore_visibility": 1.0, "codeformer_weight": 0.5, "detect_gender_input": "no", "detect_gender_source": "no", "input_faces_index": "0", "source_faces_index": "0", "console_log_level": 1}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "aura", "images": ["10", 0]}},
        }
        positive = ["6", 0]
        if pose_bytes:
            wf["11"] = {"class_type": "ControlNetLoader", "inputs": {"control_net_name": "OpenPoseXL2.safetensors"}}
            wf["12"] = {"class_type": "LoadImage", "inputs": {"image": "pose_ref.png"}}
            wf["13"] = {"class_type": "OpenposePreprocessor", "inputs": {"image": ["12", 0], "detect_hand": "enable", "detect_body": "enable", "detect_face": "enable", "resolution": 768}}
            wf["14"] = {"class_type": "ControlNetApplyAdvanced", "inputs": {"positive": ["6", 0], "negative": ["7", 0], "control_net": ["11", 0], "image": ["13", 0], "strength": 0.55, "start_percent": 0.0, "end_percent": 0.7}}
            positive = ["14", 0]
        wf["3"] = {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": positive, "negative": ["7", 0], "latent_image": ["5", 0], "seed": random.randint(0, 2147483647), "steps": steps, "cfg": cfg, "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1.0}}
        return wf

    async def run_once(ckpt_name: str) -> bytes | None:
        payload = {"input": {"workflow": build_workflow(ckpt_name), "images": images_input}}
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                r = await client.post(f"https://api.runpod.ai/v2/{endpoint}/run", json=payload, headers=headers)
                r.raise_for_status()
                job_id = r.json().get("id")
            if not job_id:
                return None
            async with httpx.AsyncClient(timeout=60) as client:
                for _ in range(150):  # up to ~25 min
                    await asyncio.sleep(10)
                    s = await client.get(f"https://api.runpod.ai/v2/{endpoint}/status/{job_id}", headers=headers)
                    s.raise_for_status()
                    d = s.json()
                    status = d.get("status")
                    if status in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
                        if status != "COMPLETED":
                            logger.error("serverless generation failed: %s", str(d)[:500])
                            return None
                        images = (d.get("output") or {}).get("images") or []
                        if not images:
                            logger.error("serverless returned no images: %s", str(d)[:300])
                            return None
                        return base64.b64decode(images[0].get("data", ""))
        except Exception:
            logger.exception("serverless generation failed with checkpoint %s", ckpt_name)
            return None
        return None

    checkpoints = [settings.nsfw_checkpoint]
    if settings.nsfw_checkpoint_fallback and settings.nsfw_checkpoint_fallback != settings.nsfw_checkpoint:
        checkpoints.append(settings.nsfw_checkpoint_fallback)

    for ckpt in checkpoints:
        result = await run_once(ckpt)
        if result:
            return result
        logger.warning("NSFW generation failed with checkpoint %s", ckpt)

    return None


async def generate_comfyui_reactor(
    prompt: str,
    *,
    width: int = 832,
    height: int = 1216,
    steps: int = 35,
    cfg: float = 5.0,
) -> bytes | None:
    """Generate a full-body image, then swap the reference face on with ReActor."""
    settings = get_settings()
    if not settings.runpod_comfyui_url:
        return None
    url = settings.runpod_comfyui_url.rstrip("/")
    headers = {"Authorization": "Bearer " + (settings.runpod_comfyui_password or "")}
    neg = "deformed, bad anatomy, extra limbs, extra fingers, disfigured, cartoon, anime, 3d render, blurry, low quality, worst quality, clothed, wearing clothes, bra, underwear, bikini, pasties, censored, mosaic, close-up, cropped, upper body, half body, torso, headshot, from waist up, cowboy shot, medium shot, legs cut off, body part closeup"

    workflow = {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "JuggernautXL_V9.safetensors"}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": neg, "clip": ["4", 1]}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "3": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0], "seed": random.randint(0, 2147483647), "steps": steps, "cfg": cfg, "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "1": {"class_type": "LoadImage", "inputs": {"image": "aura_reference.jpg"}},
        "10": {"class_type": "ReActorFaceSwap", "inputs": {"enabled": True, "input_image": ["8", 0], "source_image": ["1", 0], "swap_model": "inswapper_128.onnx", "facedetection": "retinaface_resnet50", "face_restore_model": "none", "face_restore_visibility": 1.0, "codeformer_weight": 0.5, "detect_gender_input": "no", "detect_gender_source": "no", "input_faces_index": "0", "source_faces_index": "0", "console_log_level": 2}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "aura_reactor", "images": ["10", 0]}},
    }

    async with httpx.AsyncClient(timeout=300) as client:
        try:
            r = await client.post(url + "/prompt", json={"prompt": workflow}, headers=headers)
            r.raise_for_status()
            pid = r.json().get("prompt_id")
        except Exception:
            logger.exception("ComfyUI ReActor submit failed")
            return None
        if not pid:
            return None
        for _ in range(200):
            await asyncio.sleep(2)
            try:
                r2 = await client.get(url + "/history/" + pid, headers=headers)
                h = r2.json().get(pid)
            except Exception:
                continue
            if h:
                if h.get("status", {}).get("status_str") == "error":
                    logger.error("ComfyUI ReActor errored: %s", str(h.get("status", {}))[:500])
                    return None
                images = h.get("outputs", {}).get("9", {}).get("images", [])
                if images:
                    img = images[0]
                    try:
                        r3 = await client.get(
                            url + "/view?filename=" + img["filename"]
                            + "&subfolder=" + img.get("subfolder", "") + "&type=output",
                            headers=headers,
                        )
                        r3.raise_for_status()
                        return r3.content
                    except Exception:
                        logger.exception("ComfyUI ReActor image download failed")
                        return None
    return None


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


async def generate_flux_serverless(
    prompt: str,
    *,
    width: int = 768,
    height: int = 1024,
    steps: int = 25,
) -> bytes | None:
    """Generate NSFW via RunPod serverless using FLUX.1-dev + NSFW LoRA + ReActor."""
    settings = get_settings()
    if not settings.runpod_serverless_endpoint or not settings.runpod_api_key:
        return None
    endpoint = settings.runpod_serverless_endpoint
    headers = {"Authorization": "Bearer " + settings.runpod_api_key, "Content-Type": "application/json"}

    await ensure_reference_image()

    images_input = []
    if os.path.exists(REFERENCE_PATH):
        with open(REFERENCE_PATH, "rb") as f:
            images_input = [{"name": "aura_reference.jpg", "image": base64.b64encode(f.read()).decode()}]

    workflow = {
        "4": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux1-dev-fp8.safetensors", "weight_dtype": "default"}},
        "5": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "clip_l.safetensors", "clip_name2": "t5xxl_fp8_e4m3fn.safetensors", "type": "flux"}},
        "6": {"class_type": "VAELoader", "inputs": {"vae_name": "flux-vae-bf16.safetensors"}},
        "7": {"class_type": "LoraLoader", "inputs": {"lora_name": "sldr_flux_nsfw_v2-studio.safetensors", "strength_model": 1.0, "strength_clip": 1.0, "model": ["4", 0], "clip": ["5", 0]}},
        "8": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["7", 1]}},
        "9": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["7", 1]}},
        "10": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "11": {"class_type": "KSampler", "inputs": {"model": ["7", 0], "positive": ["8", 0], "negative": ["9", 0], "latent_image": ["10", 0], "seed": random.randint(0, 2147483647), "steps": steps, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["6", 0]}},
        "1": {"class_type": "LoadImage", "inputs": {"image": "aura_reference.jpg"}},
        "13": {"class_type": "ReActorFaceSwap", "inputs": {"enabled": True, "input_image": ["12", 0], "source_image": ["1", 0], "swap_model": "inswapper_128.onnx", "facedetection": "retinaface_resnet50", "face_restore_model": "none", "face_restore_visibility": 1.0, "codeformer_weight": 0.5, "detect_gender_input": "no", "detect_gender_source": "no", "input_faces_index": "0", "source_faces_index": "0", "console_log_level": 1}},
        "2": {"class_type": "SaveImage", "inputs": {"filename_prefix": "aura_flux", "images": ["13", 0]}},
    }

    payload = {"input": {"workflow": workflow, "images": images_input}}

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(f"https://api.runpod.ai/v2/{endpoint}/run", json=payload, headers=headers)
            r.raise_for_status()
            job_id = r.json().get("id")
        if not job_id:
            return None
        async with httpx.AsyncClient(timeout=60) as client:
            for _ in range(180):  # up to ~30 min
                await asyncio.sleep(10)
                s = await client.get(f"https://api.runpod.ai/v2/{endpoint}/status/{job_id}", headers=headers)
                s.raise_for_status()
                d = s.json()
                status = d.get("status")
                if status in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
                    if status != "COMPLETED":
                        logger.error("flux generation failed: %s", str(d)[:500])
                        return None
                    images = (d.get("output") or {}).get("images") or []
                    if not images:
                        logger.error("flux returned no images: %s", str(d)[:300])
                        return None
                    return base64.b64decode(images[0].get("data", ""))
    except Exception:
        logger.exception("flux generation failed")
        return None
    return None


async def generate_undress(
    image_bytes: bytes,
    prompt: str,
    *,
    steps: int = 25,
    denoise: float | None = None,
) -> bytes | None:
    """Img2img "undress": turn an uploaded photo into a nude version via Flux + NSFW LoRA + ReActor.

    The uploaded photo is encoded to a latent (VAEEncode) and partially denoised
    with the NSFW LoRA + nude prompt, then Aura's reference face is swapped on.
    """
    settings = get_settings()
    if not settings.runpod_serverless_endpoint or not settings.runpod_api_key:
        return None
    endpoint = settings.runpod_serverless_endpoint
    headers = {"Authorization": "Bearer " + settings.runpod_api_key, "Content-Type": "application/json"}

    await ensure_reference_image()

    images_input = [{"name": "uploaded.jpg", "image": base64.b64encode(image_bytes).decode()}]
    if os.path.exists(REFERENCE_PATH):
        with open(REFERENCE_PATH, "rb") as f:
            images_input.append({"name": "aura_reference.jpg", "image": base64.b64encode(f.read()).decode()})

    denoise = denoise if denoise is not None else settings.undress_denoise

    workflow = {
        "4": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux1-dev-fp8.safetensors", "weight_dtype": "default"}},
        "5": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "clip_l.safetensors", "clip_name2": "t5xxl_fp8_e4m3fn.safetensors", "type": "flux"}},
        "6": {"class_type": "VAELoader", "inputs": {"vae_name": "flux-vae-bf16.safetensors"}},
        "7": {"class_type": "LoraLoader", "inputs": {"lora_name": "sldr_flux_nsfw_v2-studio.safetensors", "strength_model": 1.0, "strength_clip": 1.0, "model": ["4", 0], "clip": ["5", 0]}},
        "8": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["7", 1]}},
        "9": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["7", 1]}},
        "14": {"class_type": "LoadImage", "inputs": {"image": "uploaded.jpg"}},
        "10": {"class_type": "VAEEncode", "inputs": {"pixels": ["14", 0], "vae": ["6", 0]}},
        "11": {"class_type": "KSampler", "inputs": {"model": ["7", 0], "positive": ["8", 0], "negative": ["9", 0], "latent_image": ["10", 0], "seed": random.randint(0, 2147483647), "steps": steps, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": denoise}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["6", 0]}},
        "1": {"class_type": "LoadImage", "inputs": {"image": "aura_reference.jpg"}},
        "13": {"class_type": "ReActorFaceSwap", "inputs": {"enabled": True, "input_image": ["12", 0], "source_image": ["1", 0], "swap_model": "inswapper_128.onnx", "facedetection": "retinaface_resnet50", "face_restore_model": "none", "face_restore_visibility": 1.0, "codeformer_weight": 0.5, "detect_gender_input": "no", "detect_gender_source": "no", "input_faces_index": "0", "source_faces_index": "0", "console_log_level": 1}},
        "2": {"class_type": "SaveImage", "inputs": {"filename_prefix": "aura_undress", "images": ["13", 0]}},
    }

    payload = {"input": {"workflow": workflow, "images": images_input}}

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(f"https://api.runpod.ai/v2/{endpoint}/run", json=payload, headers=headers)
            r.raise_for_status()
            job_id = r.json().get("id")
        if not job_id:
            return None
        async with httpx.AsyncClient(timeout=60) as client:
            for _ in range(180):  # up to ~30 min
                await asyncio.sleep(10)
                s = await client.get(f"https://api.runpod.ai/v2/{endpoint}/status/{job_id}", headers=headers)
                s.raise_for_status()
                d = s.json()
                status = d.get("status")
                if status in ("COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"):
                    if status != "COMPLETED":
                        logger.error("undress generation failed: %s", str(d)[:500])
                        return None
                    images = (d.get("output") or {}).get("images") or []
                    if not images:
                        logger.error("undress returned no images: %s", str(d)[:300])
                        return None
                    return base64.b64decode(images[0].get("data", ""))
    except Exception:
        logger.exception("undress generation failed")
        return None
    return None


async def generate_selfie(prompt: str, use_nsfw_lora: bool = False) -> bytes | None:
    """Generate a selfie: SFW via GPT Image, NSFW via Flux (fallback to SDXL)."""
    settings = get_settings()
    if use_nsfw_lora:
        if settings.runpod_serverless_endpoint:
            result = await generate_flux_serverless(prompt)
            if result:
                return result
            logger.warning("Flux NSFW failed; falling back to SDXL")
            result = await generate_comfyui_serverless(prompt)
            if result:
                return result
        if settings.runpod_comfyui_url:
            # Try ReActor face swap first (correct face + full body); fall back to no-face.
            swapped = await generate_comfyui_reactor(prompt)
            if swapped:
                return swapped
            logger.warning("ReActor face swap failed; falling back to no-face generation")
            return await generate_comfyui(
                prompt,
                width=832,
                height=1216,
            )
        return None
    return await generate_gpt_image(
        prompt,
        reference_url=settings.reference_image_url,
        quality=settings.fal_quality or "low",
    )
