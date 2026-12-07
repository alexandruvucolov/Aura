# Aura — Telegram AI Companion

An asynchronous Python Telegram bot that behaves like a realistic, conversational
AI girlfriend. Aura keeps short-term chat context, extracts long-term facts about
you, types like a human (short, split bubbles with realistic pacing), sends voice
notes and photos, and checks in proactively when you go quiet — monetized with
Telegram Stars.

## Features

- **Human-like texting** — incoming messages are debounced (2–4s) so rapid
  follow-ups are answered as one exchange; replies are split into short bubbles
  using a `|||` delimiter, with typing indicators and character-based pacing.
- **Two-tier memory** — a 30-message sliding window (SQLite) for immediate
  context, plus an auto-extracted long-term fact store injected back into the
  prompt before every reply.
- **Time-aware persona** — Aura knows the current time and how long it's been
  since you last texted, so she reacts naturally to gaps and late-night messages.
- **Romanian-first** — Aura lives in Iași (Europe/Bucharest timezone) and chats in
  Romanian by default.
- **SFW selfies** — OpenAI GPT Image (`gpt-image-2/edit`) with a fixed reference
  face, so Aura always looks the same.
- **NSFW images** — FLUX.1-dev + SLDR NSFW LoRA + ReActor face swap, generated
  uncensored on a RunPod serverless endpoint (SDXL fallback).
- **Voice notes** — ElevenLabs or Edge TTS, converted to Ogg/Opus via `ffmpeg`.
- **Voice input (STT)** — Aura hears your voice notes too (Whisper transcription).
- **Undress / img2img** — upload a photo and get a nude version (Flux img2img + ReActor).
- **Image gallery & regenerate** — every photo is saved; regenerate or change pose with one tap.
- **Referrals** — share your invite link (`t.me/…?start=ref_…`) and earn rewards.
- **Free trial** — new users get a few free NSFW images before the hard paywall.
- **Mini App** — a Telegram WebApp for profile, pricing and gallery.
- **Proactive check-ins** — an APScheduler job pings you after 18–36 hours of
  silence, within daytime hours, with a cooldown to avoid spam.
- **Monetization** — Telegram Stars: Premium / Super Premium subscriptions, NSFW
  credit packs, daily limits, and an 18+ age gate.

## Architecture

```
Telegram ──> aiogram bot (Oracle VM)
                 ├──> OpenRouter      (LLM chat)
                 ├──> FAL             (GPT Image — SFW selfies)
                 ├──> RunPod          (serverless Flux — NSFW images + ReActor)
                 ├──> ElevenLabs/Edge (TTS voice notes)
                 └──> SQLite          (companion.db: messages, facts, billing, usage)
```

- The **bot** runs as a systemd service on an Oracle Cloud VM.
- **NSFW images** run on a RunPod **serverless** endpoint: a ComfyUI workflow
  (FLUX.1-dev fp8 + SLDR NSFW LoRA → KSampler → ReActor face swap). Models live on
  a RunPod network volume; the worker image is built by GitHub Actions
  (`.github/workflows/build-worker.yml`).
- See `RUNBOOK.md` for restart/deploy procedures and `worker/README.md` for the
  worker details.

## Tech stack

- Python 3.12+
- [aiogram](https://aiogram.dev) 3.x — async Telegram framework
- [OpenAI SDK](https://github.com/openai/openai-python) → [OpenRouter](https://openrouter.ai) for LLM calls
- SQLite via `aiosqlite`
- [APScheduler](https://apscheduler.readthedocs.io) 3.x for proactive pings
- `pydantic-settings` for typed configuration
- `httpx` for FAL / RunPod / ElevenLabs HTTP calls
- `edge-tts` / ElevenLabs for voice

## Project structure

```text
Aura/
├── .env.example              # all configuration variables (placeholders)
├── .gitignore
├── requirements.txt
├── README.md
├── RUNBOOK.md                # restart / deploy runbook
├── tests/
│   └── smoke_test.py         # offline sanity checks (no token / network needed)
├── worker/                   # RunPod serverless worker (Flux NSFW pipeline)
│   ├── Dockerfile
│   ├── extra_model_paths.yaml
│   ├── download_models.py
│   └── patch_reactor.py
└── bot/
    ├── __init__.py
    ├── __main__.py           # entry point & scheduler startup
    ├── config.py             # typed environment settings (Pydantic)
    ├── persona.py            # system prompt, personality rules & backstory
    ├── container.py          # shared dependency container
    ├── middlewares.py        # injects the container into handlers
    ├── handlers/
    │   ├── __init__.py
    │   ├── commands.py       # /start, /reset, /memory, /status
    │   ├── chat.py           # debouncing, typing simulation, multi-bubble output
    │   └── payments.py       # /premium, Telegram Stars invoices, payment handling
    ├── services/
    │   ├── __init__.py
    │   ├── llm.py            # OpenRouter async client & response splitter
    │   ├── memory.py         # sliding window + long-term fact extraction/retrieval
    │   ├── media.py          # TTS voice notes & image generation (Flux / GPT Image)
    │   ├── billing.py        # entitlement / monetization (Telegram Stars)
    │   └── scheduler.py      # proactive check-in background job
    └── db/
        ├── __init__.py
        └── database.py       # SQLite schema & async CRUD helpers
```

## Setup

1. **Create a virtual environment** (Python 3.12+):

   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   ```

2. **Install dependencies**:

   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables**:

   ```bash
   cp .env.example .env
   # then edit .env and fill in BOT_TOKEN and OPENROUTER_API_KEY
   ```

4. **Run the bot**:

   ```bash
   python -m bot
   ```

   The SQLite database (`companion.db`) is created automatically on first run.

## Environment variables

### Required

| Variable | Description |
| --- | --- |
| `BOT_TOKEN` | Telegram bot token from [@BotFather](https://t.me/BotFather) |
| `OPENROUTER_API_KEY` | OpenRouter API key |

### LLM (OpenRouter)

| Variable | Default | Description |
| --- | --- | --- |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | OpenRouter base URL |
| `OPENROUTER_MODEL` | `mistralai/mistral-small-24b-instruct-2501` | Main chat model (`.env` uses `deepseek/deepseek-v4.1-flash`) |
| `SUMMARY_MODEL` | `openai/gpt-4o-mini` | Model for background fact extraction (`.env` uses `thedrummer/unslopnemo-12b`) |

### Database

| Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite+aiosqlite:///./companion.db` | SQLite URL |

### Persona / behaviour

| Variable | Default | Description |
| --- | --- | --- |
| `TIMEZONE` | `Europe/Bucharest` | IANA timezone |
| `ALLOW_UNFILTERED` | `false` | `true` = discuss mature/explicit topics without refusal |
| `CHECKIN_MIN_HOURS` / `CHECKIN_MAX_HOURS` | `18` / `36` | Inactivity window for proactive pings |
| `CHECKIN_DAY_START` / `CHECKIN_DAY_END` | `9` / `22` | Daytime window (24h) for check-ins |

### Voice

| Variable | Default | Description |
| --- | --- | --- |
| `TTS_PROVIDER` | `edge` | `edge` (free) or `elevenlabs` |
| `EDGE_VOICE` | `ro-RO-AlinaNeural` | Edge TTS voice |
| `ELEVENLABS_API_KEY` / `ELEVENLABS_VOICE_ID` | — | ElevenLabs voice notes |

### SFW selfies (FAL / GPT Image)

| Variable | Default | Description |
| --- | --- | --- |
| `FAL_KEY` | — | FAL API key |
| `FAL_QUALITY` | `low` | GPT Image quality (`low`/`medium`/`high`/`auto`) |
| `REFERENCE_IMAGE_URL` | — | Fixed face reference (GPT Image edit + RunPod face swap) |

### NSFW images (RunPod serverless)

| Variable | Default | Description |
| --- | --- | --- |
| `RUNPOD_API_KEY` | — | RunPod API key |
| `RUNPOD_SERVERLESS_ENDPOINT` | — | Serverless endpoint id (Flux NSFW pipeline) |
| `NSFW_TRIGGER` | `goala` | Comma-separated trigger word(s) for NSFW selfies |
| `SELFIE_NSFW_PROMPT` | — | NSFW prompt suffix (applied only on trigger) |

### Monetization (Telegram Stars)

| Variable | Default | Description |
| --- | --- | --- |
| `OWNER_ID` | — | Telegram user id of the owner (unlimited access) |
| `PREMIUM_STARS` | `300` | Premium (30 days) price |
| `SUPER_PREMIUM_STARS` | `900` | Super Premium (30 days) price |
| `NSFW_PACK_STARS` / `NSFW_PACK_SIZE` | `400` / `5` | Extra NSFW pack price / size |
| `NSFW_EXTRA_STARS` | `80` | Single extra NSFW image price |
| `SFW_FREE_DAILY_LIMIT` | `1` | Free-tier SFW selfies per day |
| `PREMIUM_SFW_DAILY_LIMIT` | `3` | Premium SFW selfies per day |
| `SUPER_SFW_DAILY_LIMIT` | `5` | Super Premium SFW selfies per day |
| `SUPER_NSFW_DAILY_LIMIT` | `5` | Super Premium NSFW images per day |
| `SUBSCRIPTION_DAYS` | `30` | Subscription length in days |

## How it works

1. **Message buffering** (`handlers/chat.py`): every text is stored immediately,
   then a per-user debouncer waits a random 2–4s. If more texts arrive, the timer
   resets and they are combined into one prompt context.
2. **Output splitting** (`services/llm.py`): the persona prompt instructs the LLM
   to separate thoughts with `|||`. The reply is split, a `typing` chat action is
   sent, the bot waits `0.05s × characters` (capped at 4s), then sends each bubble
   sequentially.
3. **Memory** (`services/memory.py`): short-term context is the last 30 messages.
   Every 10 user messages a background LLM call extracts durable facts and stores
   them. Before each reply the top facts matching the user's text are injected
   into the system prompt.
4. **Persona** (`persona.py`): defines Aura's identity and texting quirks, and
   dynamically injects the current local time and time elapsed since the last
   message.
5. **Scheduler** (`services/scheduler.py`): runs hourly, checks each user's last
   interaction time, and sends a subtle proactive message when the user has been
   quiet for 18–36 hours during daytime, then sets a cooldown.

### Media (photos & voice)

- **SFW selfies** — triggered by *"trimite-mi o poză"* / *"cum arăți"* / *"selfie"*.
  Sent to FAL's `openai/gpt-image-2/edit` with the fixed reference face, so Aura
  always looks the same.
- **NSFW images** — triggered when `NSFW_TRIGGER` (e.g. *"goala"*) is present.
  Runs a ComfyUI workflow on the RunPod serverless endpoint: FLUX.1-dev fp8 +
  SLDR NSFW LoRA → KSampler → ReActor face swap. Falls back to an SDXL workflow
  (RealVisXL / Juggernaut) if Flux fails.
- **Voice notes** — triggered by *"mesaj vocal"* / *"vorbește-mi"* / *"voice note"*.
  Generated with ElevenLabs or Edge TTS, converted to Ogg/Opus via `ffmpeg`.

All media is gated by the billing tier (see below).

### Monetization

- **Free** — 1 SFW selfie/day, no voice, no NSFW.
- **Premium** — voice + more SFW selfies/day.
- **Super Premium** — everything + NSFW images/day (age-verified).
- Extra NSFW credits can be bought as packs once the daily limit is exhausted.

All payments use Telegram Stars (`XTR`) via `send_invoice`.

## Language model & uncensored topics

Aura uses **DeepSeek V4.1 Flash** (`deepseek/deepseek-v4.1-flash`) for strong
Romanian conversation. It's an aligned model, so for very explicit/adult topics
it may still refuse despite `ALLOW_UNFILTERED=true` — the bot falls back to canned
in-character replies so Aura never breaks character or goes silent. For fully
uncensored roleplay, set `UNCENSORED_MODEL` to an abliterated model (e.g.
`cognitivecomputations/dolphin-mistral-24b-venice-edition`) — the bot then routes
chat through it whenever `ALLOW_UNFILTERED=true`.

## Testing

Run the offline smoke test (no bot token or network required):

```bash
python tests/smoke_test.py
```

It validates response splitting, persona prompt generation, the SQLite CRUD
layer, and fact relevance scoring.

## Deployment

The bot runs as a systemd service on an Oracle Cloud VM; NSFW images run on a
RunPod serverless endpoint. See **RUNBOOK.md** for the full restart/deploy
procedure, including how to point the RunPod endpoint at a rebuilt worker image.

## Development milestones

1. **Phase 1 — MVP echo & LLM loop** ✅
2. **Phase 2 — realism layer** (persona, debouncing, multi-bubble, typing) ✅
3. **Phase 3 — long-term memory & proactive pings** ✅
4. **Phase 4 — voice & photos** ✅
5. **Phase 5 — monetization** (Telegram Stars subscriptions, credits, age gate) ✅
6. **Phase 6 — NSFW image pipeline** (FLUX.1-dev + NSFW LoRA + ReActor on RunPod serverless) ✅
