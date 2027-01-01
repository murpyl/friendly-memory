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


def test_calendar_png_rendering_and_discord_summary_post() -> None:
    from datetime import date

    from friendly_memory.calendar_image import (
        render_month_calendar_png,
        render_year_heatmap_png,
    )
    from friendly_memory.discord_summary import post_discord_calendar_summary

    days = {
        "2026-12-30": {"date": "2026-12-30", "rating": 9, "notes": "Great sunset", "attachments": []},
        "2026-12-31": {"date": "2026-12-31", "rating": 7, "notes": "Quiet evening", "attachments": []},
    }
    stats = {"total_logged": 2, "average_all": 8.0, "average_30d": 8.0, "current_streak": 2}

    year_png = render_year_heatmap_png(days, year=2026, stats=stats)
    month_png = render_month_calendar_png(days, year=2026, month=12)
    assert year_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert month_png.startswith(b"\x89PNG\r\n\x1a\n")

    posted = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/messages"):
            return httpx.Response(
                200,
                json=[
                    # Newest first (Discord API order): separate photo follow-up after rating
                    {
                        "id": "502",
                        "content": "",
                        "timestamp": "2026-12-31T06:15:00+00:00",
                        "author": {"id": "999", "bot": False},
                        "attachments": [
                            {
                                "url": "https://cdn.discordapp.com/attachments/1/2/sunset.png",
                                "filename": "sunset.png",
                            }
                        ],
                    },
                    {
                        "id": "500",
                        "content": "9/10 Great sunset",
                        "timestamp": "2026-12-31T06:10:00+00:00",
                        "author": {"id": "999", "bot": False},
                        "attachments": [],
                    },
                    {
                        "id": "499",
                        "content": "8/10 Earlier check-in",
                        "timestamp": "2026-12-31T05:00:00+00:00",
                        "author": {"id": "999", "bot": False},
                        "attachments": [],
                    },
                ],
            )
        if request.method == "GET" and request.url.path.endswith("/channels/123456789012345678"):
            return httpx.Response(200, json={"id": "123456789012345678", "guild_id": "444555666"})
        if request.method == "POST":
            posted.append(request.content)
            return httpx.Response(200, json={"id": "501"})
        return httpx.Response(404)

    async def run() -> str:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await post_discord_calendar_summary(
                "bot-token",
                "123456789012345678",
                tz_name="America/Los_Angeles",
                reference_date=date(2026, 12, 31),
                http_client=client,
            )

    detail = asyncio.run(run())
    assert "1 logged day" in detail
    assert len(posted) == 1
    assert b"month-calendar.png" in posted[0]
    assert b"year-heatmap.png" in posted[0]
    # Primary date links to the rating message (500), photo links to 502, earlier check-in to 499
    assert b"https://discord.com/channels/444555666/123456789012345678/500" in posted[0]
    assert b"https://discord.com/channels/444555666/123456789012345678/502" in posted[0]
    assert b"https://discord.com/channels/444555666/123456789012345678/499" in posted[0]


def test_discord_sync_preserves_newer_web_rating_and_retries_failed_attachment(
    tmp_path: Path,
) -> None:
    cfg = AppConfig.from_env(data_dir=tmp_path / "data")
    cfg.ensure_dirs()
    db = Database(cfg.db_path)
    db.save_notification_settings(
        {
            "timezone": "UTC",
            "discord": {
                "bot_token": "tok",
                "channel_id": "123456789012345678",
            },
        }
    )
    # Web edit saved with current UTC timestamp (newer than 2025 message)
    db.upsert_day("2025-01-10", 9, "Web correction")

    cdn_attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "discord.com":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "201",
                        "content": "4/10 Older discord reply",
                        "timestamp": "2025-01-10T22:00:00+00:00",
                        "author": {"id": "999", "bot": False},
                        "attachments": [
                            {
                                "url": "https://cdn.discordapp.com/attachments/1/2/pic.png",
                                "filename": "pic.png",
                                "content_type": "image/png",
                            }
                        ],
                    }
                ],
            )
        if request.url.host == "cdn.discordapp.com":
            cdn_attempts["count"] += 1
            if cdn_attempts["count"] == 1:
                return httpx.Response(503)
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nretryok")
        return httpx.Response(404)

    async def run() -> tuple[dict, dict]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first = await sync_discord_channel(db, cfg, http_client=client)
            second = await sync_discord_channel(db, cfg, http_client=client)
            return first, second

    first, second = asyncio.run(run())
    # First attempt failed CDN download, so message was NOT marked synced
    assert first["synced_messages"] == 0
    assert first["synced_attachments"] == 0
    # Second attempt succeeded and imported the attachment
    assert second["synced_messages"] == 1
    assert second["synced_attachments"] == 1

    # Newer web rating (9) was preserved instead of overwritten by older Discord rating (4)
    day = db.get_day("2025-01-10")
    assert day is not None
    assert day["rating"] == 9
    assert len(day["attachments"]) == 1


def test_build_summary_embed_respects_description_budget_without_truncating_links() -> None:
    from datetime import date

    from friendly_memory.discord_summary import MAX_EMBED_DESCRIPTION_LEN, build_summary_embed

    days = {}
    for d in range(1, 15):
        day_str = f"2026-12-{d:02d}"
        base_id = 100000000000000000 + d * 100
        att_ids = [str(base_id + i) for i in range(1, 7)]
        extra_ids = [str(base_id + 50 + i) for i in range(1, 5)]
        days[day_str] = {
            "date": day_str,
            "rating": 8,
            "notes": "Long detailed note about everything that happened today " * 3,
            "attachments": [{"filename": f"p{i}.png", "url": "https://cdn.discordapp.com/x.png"} for i in range(6)],
            "message_id": str(base_id),
            "message_ids": [str(base_id), *att_ids, *extra_ids],
            "attachment_message_ids": att_ids,
        }
    stats = {"total_logged": 14, "average_all": 8.0, "average_30d": 8.0, "current_streak": 14}
    embed = build_summary_embed(
        days,
        stats,
        reference_date=date(2026, 12, 14),
        guild_id="111222333444555666",
        channel_id="999888777666555444",
    )
    desc = embed["description"]
    assert len(desc) <= MAX_EMBED_DESCRIPTION_LEN
    # Every Markdown link in the description must be properly closed (no mid-URL slice)
    assert desc.count("[") == desc.count("]")
    assert desc.count("(") == desc.count(")")
    assert "more" in desc


