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
- **Multilingual** — Aura chats in Romanian by default, switches to Russian for
  Russian speakers, and answers everyone else in English (Europe/Bucharest timezone).
- **SFW selfies** — OpenAI GPT Image (`gpt-image-2/edit`) with a fixed reference
  face, so Aura always looks the same.
- **Voice notes** — ElevenLabs or Edge TTS, converted to Ogg/Opus via `ffmpeg`.
- **Voice input (STT)** — Aura hears your voice notes too (Whisper transcription),
  and answers Premium users with a voice note of her own.
- **Semantic memory** — remembered facts are ranked by meaning (embeddings), so they
  are recalled in any language; users can review and delete them with `/memory`.
- **Sticky language** — the chat language is stored per user, so a short "ok" never
  flips it.
- **Photo understanding** — Aura looks at the photos users send (vision model) and
  reacts to what is in them.
- **Image gallery & regenerate** — every photo is saved; regenerate or change pose with one tap.
- **Referrals** — share your invite link (`t.me/…?start=ref_…`) and earn rewards.
- **Mini App** — a Telegram WebApp for profile, pricing and gallery.
- **Proactive check-ins** — an APScheduler job pings you after 18–36 hours of
  silence, within daytime hours, with a cooldown to avoid spam.
- **Monetization** — Telegram Stars: Premium / Super Premium subscriptions with
  daily selfie limits.

## Architecture

```
Telegram ──> aiogram bot (Oracle VM)
                 ├──> OpenRouter      (LLM chat)
                 ├──> FAL             (GPT Image — SFW selfies)
                 ├──> ElevenLabs/Edge (TTS voice notes)
                 └──> SQLite          (companion.db: messages, facts, billing, usage)
```

- The **bot** runs as a systemd service on an Oracle Cloud VM.
- See `RUNBOOK.md` for restart/deploy procedures.

## Tech stack

- Python 3.12+
- [aiogram](https://aiogram.dev) 3.x — async Telegram framework
- [OpenAI SDK](https://github.com/openai/openai-python) → [OpenRouter](https://openrouter.ai) for LLM calls
- SQLite via `aiosqlite`
- [APScheduler](https://apscheduler.readthedocs.io) 3.x for proactive pings
- `pydantic-settings` for typed configuration
- `httpx` for FAL / ElevenLabs HTTP calls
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
    │   ├── media.py          # TTS voice notes & SFW image generation (GPT Image)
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
| `CHECKIN_MIN_HOURS` / `CHECKIN_MAX_HOURS` | `18` / `36` | Inactivity window for proactive pings |
| `CHECKIN_DAY_START` / `CHECKIN_DAY_END` | `9` / `22` | Daytime window (24h) for check-ins |

### Voice

| Variable | Default | Description |
| --- | --- | --- |
| `TTS_PROVIDER` | `edge` | `edge` (free) or `elevenlabs` |
| `EDGE_VOICE` | `ro-RO-AlinaNeural` | Edge TTS voice (Romanian) |
| `EDGE_VOICE_RU` / `EDGE_VOICE_EN` | `ru-RU-SvetlanaNeural` / `en-US-JennyNeural` | Edge TTS voices for Russian / English |
| `ELEVENLABS_API_KEY` / `ELEVENLABS_VOICE_ID` | — | ElevenLabs voice notes (Romanian voice) |
| `ELEVENLABS_VOICE_ID_RU` / `ELEVENLABS_VOICE_ID_EN` | — | ElevenLabs voices for Russian / English |
| `DEFAULT_LANGUAGE` | `ro` | Fallback language when detection fails |
| `LANGUAGE_MODEL` | `openai/gpt-4o-mini` | Model that classifies the message language |
| `VOICE_REPLY_TO_VOICE` | `true` | Answer a voice note with a voice note (voice access required) |
| `VOICE_REPLY_MAX_CHARS` | `500` | Longer replies are sent as text instead |

### Memory and vision

| Variable | Default | Description |
| --- | --- | --- |
| `MEMORY_EMBEDDINGS` | `true` | Rank facts by meaning; `false` = keyword overlap only |
| `EMBEDDING_MODEL` / `EMBEDDING_DIMENSIONS` | `openai/text-embedding-3-small` / `256` | Embedding model used for fact recall |
| `VISION_ENABLED` | `true` | Let Aura look at photos users send |
| `VISION_MODEL` | `openai/gpt-4o-mini` | Vision model that describes the photo |
| `PHOTO_VISION_DAILY_LIMIT` | `20` | Photos she looks at per user per day |

### SFW selfies (FAL / GPT Image)

| Variable | Default | Description |
| --- | --- | --- |
| `FAL_KEY` | — | FAL API key |
| `FAL_QUALITY` | `low` | GPT Image quality (`low`/`medium`/`high`/`auto`) |
| `REFERENCE_IMAGE_URL` | — | Fixed face reference for GPT Image edit |

### Monetization (Telegram Stars)

| Variable | Default | Description |
| --- | --- | --- |
| `OWNER_ID` | — | Telegram user id of the owner (unlimited access) |
| `PREMIUM_STARS` | `300` | Premium (30 days) price |
| `SUPER_PREMIUM_STARS` | `900` | Super Premium (30 days) price |
| `SFW_FREE_DAILY_LIMIT` | `1` | Free-tier SFW selfies per day |
| `PREMIUM_SFW_DAILY_LIMIT` | `3` | Premium SFW selfies per day |
| `SUPER_SFW_DAILY_LIMIT` | `5` | Super Premium SFW selfies per day |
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
- **Voice notes** — triggered by *"mesaj vocal"* / *"vorbește-mi"* / *"voice note"*.
  Generated with ElevenLabs or Edge TTS, converted to Ogg/Opus via `ffmpeg`.

All media is gated by the billing tier (see below).

### Monetization

- **Free** — 1 SFW selfie/day, no voice.
- **Premium** — voice + more SFW selfies/day.
- **Super Premium** — voice + even more SFW selfies/day.

All payments use Telegram Stars (`XTR`) via `send_invoice`.

## Language model

Aura uses **DeepSeek V4.1 Flash** (`deepseek/deepseek-v4.1-flash`). Messages are
routed by language: Romanian stays Romanian, Russian stays Russian, and everything
else is answered in English. If the model returns an empty or out-of-character
reply (content filter), the bot falls back to canned in-character replies so Aura
never breaks character or goes silent.

## Testing

Run the offline smoke test (no bot token or network required):

```bash
python tests/smoke_test.py
```

It validates response splitting, persona prompt generation, the SQLite CRUD
layer, and fact relevance scoring.

## Deployment

The bot runs as a systemd service on an Oracle Cloud VM. See **RUNBOOK.md** for
the full restart/deploy procedure.

## Development milestones

1. **Phase 1 — MVP echo & LLM loop** ✅
2. **Phase 2 — realism layer** (persona, debouncing, multi-bubble, typing) ✅
3. **Phase 3 — long-term memory & proactive pings** ✅
4. **Phase 4 — voice & photos** ✅
5. **Phase 5 — monetization** (Telegram Stars subscriptions, daily limits, age gate) ✅
6. **Phase 6 — SFW-only relaunch** ✅
