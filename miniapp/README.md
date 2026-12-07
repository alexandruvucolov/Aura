# Aura Telegram Mini App

A static Telegram Mini App (WebApp) for Aura — shows her profile, pricing and a
gallery pointer. Opened from the bot via the "Deschide Aura 💎" button (shown when
`MINIAPP_URL` is set in the bot's `.env`).

## Deploy to Vercel

The app is a single static `index.html` — no build step.

1. In Vercel, **Add New Project** → import the `Aura` GitHub repo (already connected).
2. Set **Root Directory** to `miniapp/`.
3. Framework Preset: **Other** (it will auto-detect the static `index.html`).
4. Deploy, then copy the resulting HTTPS URL (e.g. `https://aura-miniapp.vercel.app`).

## Wire it into the bot

Set the URL in the bot's `.env` on the Oracle server:

```
MINIAPP_URL=https://<your-project>.vercel.app
```

Then restart the bot — the "Deschide Aura 💎" button appears at the top of the
`/premium` menu.
