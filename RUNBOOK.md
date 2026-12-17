# Aura — Restart Runbook

## Architecture
- **Bot** (Python, `python -m bot`) runs on the Oracle Cloud VM `134.98.134.8` as systemd service `aura` (user `opc`, SSH key `~/.ssh/aura.key`, code at `~/aura`).
- **SFW selfies**: OpenAI GPT Image (`gpt-image-2/edit`) + fixed reference face, low quality, portrait.
- **Voice notes**: ElevenLabs or Edge TTS, converted to Ogg/Opus via `ffmpeg`.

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
1. Send "trimite-mi o poza" (selfie trigger) from Telegram.
2. Validate: correct reference face, consistent look.

## Feature flags
- **Voice input (STT)** — voice notes are transcribed via OpenRouter Whisper (`STT_MODEL`); `STT_ENABLED=true` toggles it. Needs `ffmpeg` (already installed).
- **Gallery + regenerate** — generated images are saved under `media/` (gitignored) and listed via `/gallery`; every image has "🔄 Regenerare" / "🎭 Altă poză" buttons.
- **Referrals** — `/referral` shows the invite link (`t.me/<bot>?start=ref_<id>`); reward via `REFERRAL_REWARD_DAYS`.
- **Mini App** — `miniapp/index.html` needs HTTPS hosting (any static host, or nginx on this VM). Set `MINIAPP_URL` to enable the "Deschide Aura 💎" button.

## Compliance notes
- Aura is positioned as an **AI companion** — the `/start` message and the bot's profile description say so. The persona stays in character but never claims to be a real human.
- **SFW-only**: selfies are safe-for-work images of the fictional character; no adult content.
