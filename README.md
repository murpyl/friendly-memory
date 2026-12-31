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

Open `http://127.0.0.1:8000` in your browser, then open **Notifications** to set your reminder time and channel.

### Options & Environment Variables

| CLI Flag | Env Var | Default |
| --- | --- | --- |
| `--host` | `FRIENDLY_MEMORY_HOST` | `127.0.0.1` |
| `--port` | `FRIENDLY_MEMORY_PORT` | `8000` |
| `--data-dir` | `FRIENDLY_MEMORY_DATA_DIR` | `./data` |

Data is stored locally in SQLite (`data/friendly_memory.db`) and uploaded files in `data/uploads/`.

## Tests

```bash
uv run pytest
```
