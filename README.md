# Friendly Memory

A personal daily tracker web app that pings you each evening (default 10:00 PM) to rate your day out of 10, jot down notes, and attach photos or files.

## Features

- **Color-coded Year Grid & Month Calendar**: 1–10 goodness scale from red (1) through yellow (5) to emerald green (10).
- **Hover Previews**: Hover over any day cell to see its score, notes, and image thumbnail.
- **Day Detail Page**: Click any day to rate it (1–10), write justification/notes, and drag-and-drop file attachments (with inline image previews).
- **Scheduled External Notifications**: Built-in daily scheduler (default `22:00`, configurable time & timezone) supporting:
  - **ntfy** (free push notifications to phone/desktop with just a topic name)
  - **Discord** (webhook)
  - **Telegram** (bot token + chat ID)
  - **Email** (SMTP)

## Quick Start

Requires Python 3.10+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv run friendly-memory
```

Or double-click `open-friendly-memory.command` on macOS (runs `friendly-memory --open --auto-stop`), which starts the server, opens today's check-in in your browser, and stops the server ~5 seconds after you close the tab.

Open `http://127.0.0.1:8000` in your browser, then open **Notifications** to set your reminder time and channel.

### Options & Environment Variables

| CLI Flag | Env Var | Default |
| --- | --- | --- |
| `--host` | `FRIENDLY_MEMORY_HOST` | `127.0.0.1` |
| `--port` | `FRIENDLY_MEMORY_PORT` | `8000` |
| `--data-dir` | `FRIENDLY_MEMORY_DATA_DIR` | `./data` |
| `--open` | — | `false` (auto-open today's page) |
| `--auto-stop` | — | `false` (stop server after last tab closes) |

Data is stored locally in SQLite (`data/friendly_memory.db`) and uploaded files in `data/uploads/`.

## GitHub Actions (Daily Pings When Your Mac Is Off)

`.github/workflows/daily-reminder.yml` runs hourly and sends a reminder at **10:00 PM in your local timezone** (DST-aware).

1. Open your repo on GitHub → **Settings → Secrets and variables → Actions**.
2. Under **Variables**, add:
   - `NOTIFICATION_CHANNEL`: `ntfy`, `discord`, `telegram`, or `email` (default: `ntfy`)
   - `NOTIFICATION_TIMEZONE`: your IANA timezone, e.g. `America/Los_Angeles` or `Europe/Madrid`
   - `NOTIFICATION_HOUR` *(optional)*: local 24h hour (default: `22` for 10pm)
   - `APP_BASE_URL` *(optional)*: link included in the notification (default: `http://localhost:8000`)
3. Under **Secrets**, add the secret(s) for your chosen channel:
   - **ntfy**: `NTFY_TOPIC` (and optional `NTFY_TOKEN`)
   - **Discord**: `DISCORD_WEBHOOK_URL`
   - **Telegram**: `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`
   - **Email**: `SMTP_USERNAME`, `SMTP_PASSWORD` (plus `SMTP_HOST`, `SMTP_FROM_EMAIL`, `SMTP_TO_EMAIL` in Variables)
4. Go to **Actions → Daily Day Tracker Reminder → Run workflow** to send a test ping immediately.

## Tests

```bash
uv run pytest
```
