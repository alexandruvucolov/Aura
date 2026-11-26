# Aura — Restart Runbook

Last working version: git commit `574d905` (rotating bedroom scenes + ReActor face swap).

## Current pod
- Pod id: `hiuxqn0ap3fj9e`
- ComfyUI API: `https://hiuxqn0ap3fj9e-8188.proxy.runpod.net` (password in `.env`)
- SSH: `ssh -tt -i ~/.ssh/id_ed25519_atech_tools hiuxqn0ap3fj9e-644113ef@ssh.runpod.io`
  (the `-644113ef` suffix may change if the pod is recreated; grab the current SSH command from the RunPod dashboard → Connect)

## Saved state
- **NSFW** ("goala"): Juggernaut XL V9 (no LoRA) → full-body bedroom-scene prompt → ReActor face swap with `aura_reference.jpg` → fallback: no-face generation.
- **SFW** selfies: OpenAI GPT Image (`gpt-image-2/edit`) + reference face, low quality, portrait.

## What lives on the persistent volume (`/workspace/runpod-slim/ComfyUI`)
This volume survives pod stop/terminate, so a new pod gets everything automatically:
- Checkpoints: `JuggernautXL_V9.safetensors`, `ponyV6XL.safetensors`, `sd_xl_base_1.0.safetensors`
- ReActor plugin: `custom_nodes/ComfyUI-ReActor` (SFW filter patched off in `scripts/reactor_sfw.py` → `nsfw_image` returns False)
- ReActor deps: `onnx` + `onnxruntime-gpu` installed in the venv `.venv-cu132` (the venv uses `--system-site-packages`, so `onnx` must be force-installed with `--ignore-installed` or it silently skips to the ephemeral system copy)
- Models: `models/insightface/inswapper_128.onnx`, `models/facerestore_models/GFPGANv1.*.pth`
- Reference face: `input/aura_reference.jpg`
- ComfyUI venv: `.venv-cu132`

## Restart procedure

### 1. Start the pod
RunPod dashboard → Pods → pod `hiuxqn0ap3fj9e` → Start/Resume.
ComfyUI auto-starts on boot (runs `main.py --enable-manager --listen 127.0.0.1 --port 18188`).
Wait ~1 min, then check the API is up:
```
curl -H "Authorization: Bearer $RUNPOD_COMFYUI_PASSWORD" https://hiuxqn0ap3fj9e-8188.proxy.runpod.net/object_info > /dev/null
```
If ComfyUI is NOT auto-started, start it manually over SSH:
```bash
cd /workspace/runpod-slim/ComfyUI
nohup .venv-cu132/bin/python main.py --listen 127.0.0.1 --port 18188 > /tmp/comfyui.log 2>&1 &
```

### 2. Start bot + userbot (local)
```bash
cd /Users/alexandruvucolov/Documents/App/Projects/Aura
nohup .venv/bin/python -m bot > /tmp/bot.log 2>&1 &
nohup .venv/bin/python -u -m bot.userbot > /tmp/userbot.log 2>&1 &
```
Confirm: `grep "Run polling" /tmp/bot.log` and `grep "running as" /tmp/userbot.log`

### 3. Test
Send "trimite-mi o poza goala". First image after pod start is slow (~5–10 min, models load from network disk); after that ~40s.

