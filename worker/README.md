# Aura NSFW Serverless Worker

Custom RunPod serverless worker for Aura's NSFW image pipeline:
**Juggernaut XL V9 + ReActor face swap (reference face)**.

- Models are NOT baked into the image — they come from the network volume
  (`fg4g1kcntw`), which already contains Juggernaut, inswapper, GFPGAN, etc.
- `extra_model_paths.yaml` bridges the path mismatch (the volume stores models
  under `runpod-slim/ComfyUI/models/`, the worker expects `/runpod-volume/models/`).
- The reference face (`aura_reference.jpg`) is passed per-request via the
  serverless `images` input (base64), NOT baked.

## Deploy (RunPod GitHub integration)

1. Push this `worker/` directory to GitHub (it's part of the Aura repo).
2. RunPod → **Builds / Container Registry** → New build → connect the GitHub
   repo, set build context / Dockerfile path to `worker/Dockerfile`.
3. Create a **Serverless Endpoint** using the built image.
4. In the endpoint settings → **Advanced → Select Network Volume** → choose
   `fg4g1kcntw`.
5. Set the environment variable if needed (see below), then deploy.

## Environment (optional)
- `COMFYUI_EXTRA_MODEL_PATHS` is not needed — the `extra_model_paths.yaml` is
  baked into the image and points at the volume.
- If models aren't detected, enable `NETWORK_VOLUME_DEBUG=1` and check logs.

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

## Notes / things to verify on first build
- ReActor node install command (`comfy-node-install <git-url>`) — confirm it
  installs node deps (onnx, onnxruntime-gpu, insightface).
- The SFW-filter patch path (`/comfyui/custom_nodes/ComfyUI-ReActor/scripts/reactor_sfw.py`)
  — confirm the custom-nodes install dir is `/comfyui/custom_nodes`.
- `extra_model_paths.yaml` volume path (`/runpod-volume/runpod-slim/ComfyUI`).
