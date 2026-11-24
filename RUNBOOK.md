# Aura — Restart Runbook

Last working version: git commit `28560fc` (NSFW: rotating bedroom/house scenes + ReActor face swap).

## Saved state
- **NSFW** ("goala"): Juggernaut XL V9 (no LoRA) → full-body bedroom-scene prompt → ReActor face swap with `aura_reference.jpg` → fallback: no-face generation.
- **SFW** selfies: OpenAI GPT Image (`gpt-image-2/edit`) + reference face, low quality, portrait.
- Pod id: `jxnopw5c2vsc8k` (name `intensive_tomato_termite`).

## What lives on the pod's persistent volume (`/workspace/runpod-slim/ComfyUI`)
- Checkpoints: `JuggernautXL_V9.safetensors`, `ponyV6XL.safetensors`, `sd_xl_base_1.0.safetensors`
- ReActor plugin: `custom_nodes/ComfyUI-ReActor` (SFW filter patched off in `scripts/reactor_sfw.py`)
- Models: `models/insightface/inswapper_128.onnx`, `models/facerestore_models/GFPGANv1.*.pth`
- Reference face: `input/aura_reference.jpg`
- ComfyUI venv: `.venv-cu132`

## Restart procedure

### 1. Start the pod
RunPod dashboard → Pods → `intensive_tomato_termite` → Start. Or GraphQL:
```
mutation { podResume(input: {podId: "jxnopw5c2vsc8k"}) { id desiredStatus } }
```
The public IP / SSH port may change after restart. Get them with:
```
curl -H "Authorization: Bearer $RUNPOD_API_KEY" -X POST https://api.runpod.io/graphql \
  -d '{"query":"{ pod(input: {podId: \"jxnopw5c2vsc8k\"}) { runtime { ports { ip isIpPublic privatePort publicPort type } } } }"}'
```
SSH = the `type: tcp`, `privatePort: 22` entry (public IP + publicPort).

### 2. Start ComfyUI on the pod
```bash
ssh -i ~/.ssh/id_ed25519_atech_tools -p <SSH_PORT> root@<PUBLIC_IP>
cd /workspace/runpod-slim/ComfyUI
nohup .venv-cu132/bin/python main.py --listen 127.0.0.1 --port 18188 > /tmp/comfyui.log 2>&1 &
```
Wait ~30s and confirm: `grep "Starting server" /tmp/comfyui.log`
ComfyUI API: `https://jxnopw5c2vsc8k-8188.proxy.runpod.net` (password in `.env`).

### 3. Start bot + userbot (local)
```bash
cd /Users/alexandruvucolov/Documents/App/Projects/Aura
nohup .venv/bin/python -m bot > /tmp/bot.log 2>&1 &
nohup .venv/bin/python -u -m bot.userbot > /tmp/userbot.log 2>&1 &
```
Confirm: `grep "Run polling" /tmp/bot.log` and `grep "running as" /tmp/userbot.log`

### 4. Test
Send "trimite-mi o poza goala". First image after pod start is slow (~5–10 min, models load from network disk); after that ~40s.
