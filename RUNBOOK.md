# Aura — Restart Runbook

Last working version: git commit `2ba7a7d` (bot-only; FLUX.1-dev + SLDR NSFW LoRA on RunPod serverless, with ReActor face swap).

## Architecture
- **Bot** (Python, `python -m bot`) runs on the Oracle Cloud VM `134.98.134.8` as systemd service `aura` (user `opc`, SSH key `~/.ssh/aura.key`, code at `~/aura`).
- **NSFW images** ("goala"): FLUX.1-dev fp8 + SLDR NSFW LoRA → full-body prompt → ReActor face swap with `aura_reference.jpg`, all in one RunPod **serverless** workflow. SDXL (RealVisXL/Juggernaut) remains as fallback.
- **SFW selfies**: OpenAI GPT Image (`gpt-image-2/edit`) + reference face, low quality, portrait.

## NSFW image generation (RunPod serverless)
- Endpoint id: `2j485xp0cxj1v1` (name `obnoxious_jade_yak`).
- Worker image: `ghcr.io/alexandruvucolov/aura-worker:<sha>` — built by GitHub Actions on any `worker/**` push (see `.github/workflows/build-worker.yml`). It pushes `:latest` **and** `:<full-sha>`.
- **Important:** the endpoint template is pinned to a *specific image SHA*, not `:latest`. After a worker rebuild you must point the endpoint at the new SHA, otherwise warm workers keep serving the old image. Update via GraphQL:
  ```bash
  curl -s -X POST https://api.runpod.io/graphql \
    -H "Authorization: Bearer $RUNPOD_API_KEY" -H 'Content-Type: application/json' \
    -d '{"query":"mutation { saveTemplate(input: { id: \"<TEMPLATE_ID>\", name: \"<TEMPLATE_NAME>\", imageName: \"ghcr.io/alexandruvucolov/aura-worker:<NEW_FULL_SHA>\", containerDiskInGb: 5, volumeInGb: 0, dockerArgs: \"\", env: [] }) { id imageName } }"}'
  ```
  (Get `<TEMPLATE_ID>`/`<TEMPLATE_NAME>` via `{ myself { endpoints { template { id name imageName } } } }`.) Warm workers idle out after `idleTimeout` (120s); the next request cold-starts with the new image.

### Flux models on the network volume `fg4g1kcntw`
Mounted at `/runpod-volume` in the worker; ComfyUI is under `runpod-slim/ComfyUI` (see `worker/extra_model_paths.yaml`). Models live under `models/`:
- `unet/flux1-dev-fp8.safetensors` (~17.2 GB)
- `clip/t5xxl_fp8_e4m3fn.safetensors` (~4.9 GB) + `clip/clip_l.safetensors`
- `vae/flux-vae-bf16.safetensors`
- `loras/sldr_flux_nsfw_v2-studio.safetensors` (ungated HF)
- ReActor: `models/insightface/inswapper_128.onnx`, `facerestore_models/GFPGANv1.*.pth`

Volume quota is ~46 GB (MojoFS stalls on large writes; use a Python streaming downloader + retry loop, and verify sizes).

## Deploy bot changes to Oracle
```bash
cd /Users/alexandruvucolov/Documents/App/Projects/Aura
tar czf /tmp/aura.tar.gz bot/<changed-files...>
scp -i ~/.ssh/aura.key -o BatchMode=yes -o ConnectTimeout=30 /tmp/aura.tar.gz opc@134.98.134.8:~/
ssh -i ~/.ssh/aura.key -o BatchMode=yes -o ConnectTimeout=30 opc@134.98.134.8 \
  'tar -C ~/aura -xzf ~/aura.tar.gz && sudo systemctl restart aura && sleep 9 && sudo systemctl is-active aura'
```
Notes:
- Do **not** overwrite `~/aura/.env` or `~/aura/companion.db` — only ship code files.
- The free-tier VM can get slow under load; SSH may briefly fail with "Connection timed out during banner exchange". Retry after a minute.

## Test procedure
1. Send "trimite-mi o poza goala" (NSFW trigger `goala`) from Telegram.
2. First request cold-starts the serverless worker (~2–3 min: image pull + Flux model load from volume). Warm requests are faster.
3. Validate: full-body nude, correct reference face, no 6 fingers / fused legs / clothes.

## Direct endpoint test (optional)
```bash
cd /Users/alexandruvucolov/Documents/App/Projects/Aura
.venv/bin/python /tmp/flux_nsfw_test.py   # saves /tmp/flux_nsfw_result.png
```

## Feature flags (Phase 7)
- **Undress / img2img** — send a photo with a caption containing the trigger
  (`UNDRESS_TRIGGER`, default `dezbraca`/`undress`) or tap "🔞 Dezbracă-mă" on a photo.
- **Voice input (STT)** — voice notes are transcribed via OpenRouter Whisper
  (`STT_MODEL`); `STT_ENABLED=true` toggles it. Needs `ffmpeg` (already installed).
- **Gallery + regenerate** — generated images are saved under `media/` (gitignored)
  and listed via `/gallery`; every image has "🔄 Regenerare" / "🎭 Altă poză" buttons.
- **Referrals** — `/referral` shows the invite link (`t.me/<bot>?start=ref_<id>`);
  reward via `REFERRAL_REWARD_CREDITS` / `REFERRAL_REWARD_DAYS`.
- **Free trial** — `FREE_TRIAL_NSFW_COUNT` free NSFW images for new age-verified
  users, then the hard Super paywall. NSFW credits work for any age-verified user.
- **Uncensored roleplay** — set `UNCENSORED_MODEL` to an abliterated model; it's
  used for chat whenever `ALLOW_UNFILTERED=true`.
- **Mini App** — `miniapp/index.html` needs HTTPS hosting (any static host, or
  nginx on this VM). Set `MINIAPP_URL` to enable the "Deschide Aura 💎" button.

## Compliance notes
- Aura is positioned as an **AI companion** — the `/start` message and the bot's
  profile description say so. The persona stays in character but never claims to
  be a real human.
- **Undress** (`🔞 Dezbracă-mă`): the output is always Aura (her face via ReActor
  + her body), never the uploaded person. Market it as *"see Aura in this pose"*,
  not *"undress any photo"* — that phrasing attracts non-consensual deepfake use
  and is banned by Telegram.
- The 18+ gate is self-declared; if you move to app stores or a real payment
  processor, you'll need stronger age verification.

