from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from friendly_memory.app import create_app
from friendly_memory.config import AppConfig
from friendly_memory.db import Database
from friendly_memory.discord_sync import (
    DiscordSyncError,
    parse_discord_message,
    sync_discord_channel,
)


def test_parse_discord_message_variants() -> None:
    p1 = parse_discord_message("8/10 Great workout and finished project", default_date="2026-12-31")
    assert p1 is not None
    assert (p1.day_date, p1.rating, p1.notes) == (
        "2026-12-31",
        8,
        "Great workout and finished project",
    )

    p2 = parse_discord_message("10", default_date="2026-12-31")
    assert p2 is not None
    assert (p2.day_date, p2.rating, p2.notes) == ("2026-12-31", 10, "")

    p3 = parse_discord_message("2026-12-30 7 - Solid day", default_date="2026-12-31")
    assert p3 is not None
    assert (p3.day_date, p3.rating, p3.notes) == ("2026-12-30", 7, "Solid day")

    # Attachment-only message attaches to default date without a rating
    p4 = parse_discord_message("", default_date="2026-12-31", has_attachments=True)
    assert p4 is not None
    assert (p4.day_date, p4.rating, p4.notes) == ("2026-12-31", None, "")

    # Unrelated chatter without rating or attachments is ignored
    assert parse_discord_message("hello world", default_date="2026-12-31") is None
    assert parse_discord_message("15/10 too high", default_date="2026-12-31") is None


def test_sync_discord_channel_imports_ratings_notes_attachments_and_dedupes(
    tmp_path: Path,
) -> None:
    cfg = AppConfig.from_env(data_dir=tmp_path / "data")
    cfg.ensure_dirs()
    db = Database(cfg.db_path)
    db.save_notification_settings(
        {
            "timezone": "America/Los_Angeles",
            "discord": {
                "bot_token": "secret-bot-token",
                "channel_id": "123456789012345678",
                "allowed_user_id": "999",
            },
        }
    )

    fake_messages = [
        # Newest first (as Discord API returns)
        {
            "id": "104",
            "content": "just chatting, no score",
            "timestamp": "2026-12-31T06:30:00+00:00",
            "author": {"id": "999", "bot": False},
            "attachments": [],
        },
        {
            "id": "103",
            "content": "9/10 Amazing sunset",
            "timestamp": "2026-12-31T06:10:00+00:00",  # 2026-12-30 22:10 PST
            "author": {"id": "999", "bot": False},
            "attachments": [
                {
                    "url": "https://cdn.discordapp.com/attachments/1/2/sunset.png",
                    "filename": "sunset.png",
                    "content_type": "image/png",
                },
                {
                    "url": "https://evil.example.com/steal.png",
                    "filename": "steal.png",
                    "content_type": "image/png",
                },
            ],
        },
        {
            "id": "102",
            "content": "5/10 Wrong user",
            "timestamp": "2026-12-31T06:05:00+00:00",
            "author": {"id": "888", "bot": False},
            "attachments": [],
        },
        {
            "id": "101",
            "content": "@everyone **How was your day?**",
            "timestamp": "2026-12-31T06:00:00+00:00",
            "author": {"id": "1", "bot": True},
            "webhook_id": "777",
            "attachments": [],
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "discord.com":
            assert request.headers["Authorization"] == "Bot secret-bot-token"
            return httpx.Response(200, json=fake_messages)
        if request.url.host == "cdn.discordapp.com":
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nfake")
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    async def run() -> tuple[dict, dict]:
        async with httpx.AsyncClient(transport=transport) as client:
            first = await sync_discord_channel(db, cfg, http_client=client)
            second = await sync_discord_channel(db, cfg, http_client=client)
            return first, second

    first, second = asyncio.run(run())
    assert first["synced_messages"] == 1
    assert first["synced_attachments"] == 1
    assert first["synced_days"] == ["2026-12-30"]
    assert first["skipped_messages"] == 1

    # Second sync is a no-op (deduplicated by Discord message ID)
    assert second["synced_messages"] == 0
    assert second["synced_attachments"] == 0

    day = db.get_day("2026-12-30")
    assert day is not None
    assert day["rating"] == 9
    assert day["notes"] == "Amazing sunset"
    assert len(day["attachments"]) == 1
    assert day["attachments"][0]["filename"] == "sunset.png"


def test_discord_sync_api_status_and_validation(tmp_path: Path) -> None:
    cfg = AppConfig.from_env(data_dir=tmp_path / "data")
    app = create_app(cfg, enable_scheduler=False)
    client = TestClient(app)

    r_status = client.get("/api/discord/status")
    assert r_status.status_code == 200
    assert r_status.json()["configured"] is False

    r_sync = client.post("/api/discord/sync")
    assert r_sync.status_code == 400
    assert "Bot Token" in r_sync.json()["detail"]
