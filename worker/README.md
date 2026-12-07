# Aura NSFW Serverless Worker

Custom RunPod serverless worker for Aura's NSFW image pipeline:
**FLUX.1-dev (fp8) + SLDR NSFW LoRA + ReActor face swap (reference face)**.

- Models are NOT baked into the image — they come from the network volume
  `fg4g1kcntw` (see `extra_model_paths.yaml`). Flux models live under
  `runpod-slim/ComfyUI/models/` on the volume:
  - `unet/flux1-dev-fp8.safetensors`
  - `clip/t5xxl_fp8_e4m3fn.safetensors` + `clip/clip_l.safetensors`
  - `vae/flux-vae-bf16.safetensors`
  - `loras/sldr_flux_nsfw_v2-studio.safetensors`
- `extra_model_paths.yaml` bridges the path mismatch (the volume stores models
  under `runpod-slim/ComfyUI/models/`, the worker mounts the volume at
  `/runpod-volume`).
- The reference face (`aura_reference.jpg`) is passed per-request via the
  serverless `images` input (base64), NOT baked.

## Build & deploy

The image is built automatically by GitHub Actions
(`.github/workflows/build-worker.yml`) on any push touching `worker/**`. It pushes
to `ghcr.io/alexandruvucolov/aura-worker:latest` **and** `:<full-sha>`.

1. Push a change under `worker/`.
2. Wait for the **Build Aura worker image** workflow to finish.
3. Point the serverless endpoint at the new image SHA (it is pinned to a *specific
   SHA*, not `:latest`). See `RUNBOOK.md` → "NSFW image generation (RunPod
   serverless)" for the GraphQL `saveTemplate` command.
4. Warm workers idle out after `idleTimeout` (120s); the next request cold-starts
   with the new image.

## Request format

```json
{
  "input": {
    "workflow": { "... ComfyUI API workflow JSON ..." },
    "images": [{"name": "aura_reference.jpg", "image": "<base64 jpg>"}]
  }
}
```

Response: `output.images[0].data` = base64 PNG.

## What's baked into the image (see `Dockerfile`)

- `runpod/worker-comfyui:5.10.0-base`
- ReActor custom node + deps (torchvision, onnxruntime-gpu, insightface models)
- ControlNet aux (OpenPose preprocessor)
- ReActor SFW-filter patch (`patch_reactor.py`)
- `extra_model_paths.yaml` → points ComfyUI at the network volume
