# Aura Userbot — Archive (Telethon)

> ⚠️ **Archived & disconnected from the project.**
> This folder is a historical reference only. It is **not** imported by the Aura
> bot, **not** listed in `requirements.txt`, and **not** wired into `bot/config.py`
> or any entrypoint. The live bot runs on the Telegram **Bot API** (aiogram) only.

## What this was

In the early stage of Aura (November 2026), the project briefly ran on a **real
Telegram account** via **Telethon** (the MTProto user API) — a "userbot" — so
Aura had no "bot" badge and talked to people as a normal user account.

It was **removed on 2026-12-07** in favor of the Bot API, in commit
`2ba7a7d` ("Remove userbot (Telethon) — bot API only").

## Files in this archive

| File | Description |
|---|---|
| `userbot.py` | The full, final userbot module — as it existed just before removal (175 lines) |
| `config_snippet.py` | The settings fields it added to `bot/config.py` |

The `.gitignore` additions it also made were:

```gitignore
# Telethon userbot sessions
*.session
*.session-journal
```

## Git history

Repo: https://github.com/alexandruvucolov/Aura

| Commit | Date (local) | Message |
|---|---|---|
| `2c10375` | 2026-11-21 21:50 | Add userbot module (Telethon): Aura runs on a real Telegram account |
| `7a0b026` | 2026-11-21 22:01 | Fix userbot reply: use sender entity instead of raw user id |
| `69086cc` | 2026-11-23 23:35 | Add picture generation to userbot (same GPT Image 2 selfie logic) |
| `6c3185e` | 2026-11-23 23:39 | Userbot: send selfie as a proper photo (temp .jpg file) not a document |
| `8c63d17` | 2026-11-23 23:48 | Userbot: add ElevenLabs voice note support |
| `26ed144` | 2026-11-27 00:20 | Fix voice notes: async ffmpeg (touched `bot/userbot.py`) |
| `2ba7a7d` | 2026-12-07 22:36 | **Remove userbot (Telethon) — bot API only** |

Final version before removal lives at commit `8c385e4`:
https://github.com/alexandruvucolov/Aura/blob/8c385e4/bot/userbot.py

## What it did

Built on `Telethon.TelegramClient` (MTProto user API):

- **Human-like texting** — 2–4s debounce, `SetTypingRequest` typing indicator,
  replies split into multiple short bubbles.
- **Two-tier memory** — reused the same SQLite `Database` + `MemoryService` as the
  bot (30-message context window + long-term fact store).
- **Selfies / pictures** — reused the GPT Image 2 selfie logic, with NSFW trigger
  detection, sent as a proper `.jpg` photo.
- **Voice notes** — ElevenLabs synthesis, sent with the `record_voice` typing action.

## Known limitations (why it was abandoned)

1. **No login flow was ever implemented.** `start()` calls
   `is_user_authorized()` and raises `RuntimeError("Run the login flow first")`,
   but no `client.start(phone=…)` / OTP flow exists anywhere. `userbot_phone` was
   added to config but **never used**.
2. **`telethon` was never added to `requirements.txt`**, so it would have needed a
   manual `pip install telethon`.

## How to restore / re-enable it (if ever wanted)

1. `pip install telethon`
2. Re-add the fields from `config_snippet.py` to `bot/config.py` and set them
   via environment variables (see `.env.example` naming convention).
3. Copy `userbot.py` back to `bot/userbot.py`.
4. Implement the missing login flow (e.g. a one-off `client.start(phone=…)`
   script to persist the `*.session` file), or run it in an authorized session.
5. Re-add the `*.session` / `*.session-journal` entries to `.gitignore`.

## Original locations (in git history)

- `bot/userbot.py`
- `bot/config.py` — the `userbot_*` settings fields
- `.gitignore` — `*.session`, `*.session-journal`
