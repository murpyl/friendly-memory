from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from friendly_memory.db import Database
from friendly_memory.notifications import NotificationScheduler, send_notification


def _mock_client(captured: list[dict[str, Any]], status_code: int = 200) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "content": request.content.decode("utf-8", errors="replace"),
            }
        )
        return httpx.Response(status_code=status_code, text="ok")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_send_ntfy_discord_telegram() -> None:
    async def run() -> None:
        # ntfy
        captured: list[dict[str, Any]] = []
        async with _mock_client(captured) as client:
            detail = await send_notification(
                {
                    "channel": "ntfy",
                    "base_url": "https://memory.example.com",
                    "ntfy": {"server_url": "https://ntfy.sh", "topic": "fm-123", "token": "tok"},
                },
                "2026-12-31",
                http_client=client,
            )
        assert "ntfy" in detail
        assert captured[0]["url"] == "https://ntfy.sh/fm-123"
        assert captured[0]["headers"]["click"] == "https://memory.example.com/day/2026-12-31"
        assert captured[0]["headers"]["authorization"] == "Bearer tok"

        # discord
        captured.clear()
        async with _mock_client(captured) as client:
            detail = await send_notification(
                {
                    "channel": "discord",
                    "base_url": "http://localhost:8000",
                    "discord": {"webhook_url": "https://discord.com/api/webhooks/1/abc"},
                },
                "2026-12-31",
                http_client=client,
            )
        assert "Discord" in detail
        assert "@everyone" in captured[0]["content"]
        assert "http://localhost:8000/day/2026-12-31" in captured[0]["content"]

        # telegram
        captured.clear()
        async with _mock_client(captured) as client:
            detail = await send_notification(
                {
                    "channel": "telegram",
                    "base_url": "https://memory.example.com",
                    "telegram": {"bot_token": "123:XYZ", "chat_id": "999"},
                },
                "2026-12-31",
                http_client=client,
            )
        assert "Telegram" in detail
        assert "https://api.telegram.org/bot123:XYZ/sendMessage" == captured[0]["url"]
        assert "inline_keyboard" in captured[0]["content"]

    asyncio.run(run())


def test_scheduler_fires_once_at_configured_time(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.save_notification_settings(
        {
            "enabled": True,
            "time": "22:00",
            "timezone": "UTC",
            "skip_if_logged": True,
            "channel": "ntfy",
            "ntfy": {"server_url": "https://ntfy.sh", "topic": "daily-check"},
        }
    )
    scheduler = NotificationScheduler(db)

    async def run() -> None:
        captured: list[dict[str, Any]] = []
        async with _mock_client(captured) as client:
            # 21:59 UTC -> should not fire
            res_before = await scheduler.check_once(
                now_utc=datetime(2026, 12, 31, 21, 59, tzinfo=timezone.utc),
                http_client=client,
            )
            assert res_before is None
            assert len(captured) == 0

            # 22:00 UTC -> fires once
            res_at = await scheduler.check_once(
                now_utc=datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc),
                http_client=client,
            )
            assert res_at is not None
            assert res_at["status"] == "sent"
            assert len(captured) == 1

            # 22:05 UTC same day -> does not double-send
            res_again = await scheduler.check_once(
                now_utc=datetime(2026, 12, 31, 22, 5, tzinfo=timezone.utc),
                http_client=client,
            )
            assert res_again is None
            assert len(captured) == 1

            # Next day already logged -> skip_if_logged prevents send
            db.upsert_day("2027-01-01", 8, "Already logged!")
            res_logged = await scheduler.check_once(
                now_utc=datetime(2027, 1, 1, 22, 10, tzinfo=timezone.utc),
                http_client=client,
            )
            assert res_logged is None
            assert len(captured) == 1

            # Attachment-only unrated day -> reminder still fires
            db.add_attachment(
                attachment_id="att1",
                day_date="2027-01-02",
                filename="photo.png",
                stored_name="2027-01-02_att1.png",
                content_type="image/png",
                size_bytes=10,
            )
            res_att_only = await scheduler.check_once(
                now_utc=datetime(2027, 1, 2, 22, 0, tzinfo=timezone.utc),
                http_client=client,
            )
            assert res_att_only is not None
            assert res_att_only["status"] == "sent"
            assert len(captured) == 2

    asyncio.run(run())


def test_redirect_treated_as_notification_error() -> None:
    import pytest

    from friendly_memory.notifications import NotificationError

    async def run() -> None:
        captured: list[dict[str, Any]] = []
        async with _mock_client(captured, status_code=302) as client:
            with pytest.raises(NotificationError, match="HTTP 302"):
                await send_notification(
                    {
                        "channel": "ntfy",
                        "base_url": "http://localhost:8000",
                        "ntfy": {"server_url": "http://ntfy.sh", "topic": "fm-123"},
                    },
                    "2026-12-31",
                    http_client=client,
                )

    asyncio.run(run())

