from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from datetime import datetime, time, timedelta, timezone
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from .db import Database

logger = logging.getLogger(__name__)


class NotificationError(Exception):
    """Raised when a notification cannot be sent or is misconfigured."""


def parse_hhmm(value: str) -> time:
    try:
        parts = value.strip().split(":")
        if len(parts) != 2:
            raise ValueError
        hour, minute = int(parts[0]), int(parts[1])
        return time(hour=hour, minute=minute)
    except Exception as exc:
        raise NotificationError(f"Invalid time format '{value}'. Expected HH:MM (24-hour).") from exc


def get_zoneinfo(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError) as exc:
        raise NotificationError(f"Unknown timezone '{tz_name}'.") from exc


def build_day_url(base_url: str, day_date: str) -> str:
    cleaned = (base_url or "http://localhost:8000").strip().rstrip("/")
    return f"{cleaned}/day/{day_date}"


def next_scheduled_iso(
    settings: dict[str, Any], now_utc: datetime | None = None
) -> str | None:
    if not settings.get("enabled"):
        return None
    try:
        tz = get_zoneinfo(settings.get("timezone", "UTC"))
        target = parse_hhmm(settings.get("time", "22:00"))
    except NotificationError:
        return None
    now = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    candidate = now.replace(
        hour=target.hour, minute=target.minute, second=0, microsecond=0
    )
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate.isoformat(timespec="minutes")


def _send_email_sync(
    email_cfg: dict[str, Any], subject: str, body_text: str, day_url: str
) -> None:
    host = (email_cfg.get("smtp_host") or "").strip()
    port = int(email_cfg.get("smtp_port") or 587)
    username = (email_cfg.get("username") or "").strip()
    password = email_cfg.get("password") or ""
    from_email = (email_cfg.get("from_email") or username).strip()
    to_email = (email_cfg.get("to_email") or "").strip()
    use_tls = bool(email_cfg.get("use_tls", True))

    if not host or not to_email or not from_email:
        raise NotificationError(
            "Email requires smtp_host, from_email (or username), and to_email."
        )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_email
    msg["To"] = to_email
    msg.set_content(body_text)
    msg.add_alternative(
        f"""\
<html>
  <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1f2937; line-height: 1.5;">
    <h2 style="margin-bottom: 8px;">{subject}</h2>
    <p>Rate your day out of 10 and jot down a quick note or photo while it's fresh.</p>
    <p style="margin-top: 16px;">
      <a href="{day_url}" style="display: inline-block; padding: 10px 18px; background: #10b981; color: #ffffff; text-decoration: none; border-radius: 8px; font-weight: 600;">
        Log Today's Day
      </a>
    </p>
    <p style="font-size: 12px; color: #6b7280; margin-top: 16px;">{day_url}</p>
  </body>
</html>
""",
        subtype="html",
    )

    with smtplib.SMTP(host, port, timeout=15) as server:
        if use_tls:
            server.starttls(context=ssl.create_default_context())
        if username:
            server.login(username, password)
        server.send_message(msg)


async def send_notification(
    settings: dict[str, Any],
    day_date: str,
    *,
    is_test: bool = False,
    http_client: httpx.AsyncClient | None = None,
) -> str:
    channel = (settings.get("channel") or "ntfy").lower()
    day_url = build_day_url(settings.get("base_url", "http://localhost:8000"), day_date)
    prefix = "[Test] " if is_test else ""
    title = f"{prefix}How was your day? ({day_date})"
    body = f"Rate your day out of 10 and add notes or attachments:\n{day_url}"

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=15.0)
    try:
        if channel == "ntfy":
            cfg = settings.get("ntfy") or {}
            server_url = (cfg.get("server_url") or "https://ntfy.sh").strip().rstrip("/")
            topic = (cfg.get("topic") or "").strip().lstrip("/")
            if not topic:
                raise NotificationError("ntfy requires a topic name.")
            headers = {
                "Title": title,
                "Click": day_url,
                "Tags": "calendar,sparkles",
            }
            token = (cfg.get("token") or "").strip()
            if token:
                headers["Authorization"] = f"Bearer {token}"
            resp = await client.post(
                f"{server_url}/{topic}",
                content=body.encode("utf-8"),
                headers=headers,
            )
            if not (200 <= resp.status_code < 300):
                raise NotificationError(f"ntfy returned HTTP {resp.status_code}: {resp.text[:200]}")
            return f"Sent via ntfy ({server_url}/{topic})"

        if channel == "discord":
            cfg = settings.get("discord") or {}
            webhook_url = (cfg.get("webhook_url") or "").strip()
            if not webhook_url:
                raise NotificationError("Discord requires a webhook URL.")
            payload = {
                "content": f"@everyone **{title}**\nRate your day (1-10) and add notes/attachments: {day_url}",
                "allowed_mentions": {"parse": ["everyone"]},
                "embeds": [
                    {
                        "title": title,
                        "description": "Take 30 seconds to rate your day out of 10 and save a quick memory.",
                        "url": day_url,
                        "color": 0x10B981,
                    }
                ],
            }
            resp = await client.post(webhook_url, json=payload)
            if not (200 <= resp.status_code < 300):
                raise NotificationError(f"Discord returned HTTP {resp.status_code}: {resp.text[:200]}")
            return "Sent via Discord webhook"

        if channel == "telegram":
            cfg = settings.get("telegram") or {}
            bot_token = (cfg.get("bot_token") or "").strip()
            chat_id = (cfg.get("chat_id") or "").strip()
            if not bot_token or not chat_id:
                raise NotificationError("Telegram requires bot_token and chat_id.")
            payload: dict[str, Any] = {
                "chat_id": chat_id,
                "text": f"{title}\n\n{body}",
            }
            if day_url.startswith("https://"):
                payload["reply_markup"] = {
                    "inline_keyboard": [[{"text": "Log Today's Day", "url": day_url}]]
                }
            resp = await client.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json=payload,
            )
            if not (200 <= resp.status_code < 300):
                raise NotificationError(f"Telegram returned HTTP {resp.status_code}: {resp.text[:200]}")
            return f"Sent via Telegram (chat {chat_id})"

        if channel == "email":
            cfg = settings.get("email") or {}
            await asyncio.to_thread(_send_email_sync, cfg, title, body, day_url)
            return f"Sent email to {cfg.get('to_email')}"

        raise NotificationError(f"Unsupported notification channel '{channel}'.")
    except NotificationError:
        raise
    except Exception as exc:
        raise NotificationError(f"Failed to send {channel} notification: {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()


class NotificationScheduler:
    def __init__(self, db: Database, poll_seconds: float = 30.0) -> None:
        self.db = db
        self.poll_seconds = poll_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.check_once()
            except Exception:
                logger.exception("Error in daily notification scheduler loop")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                continue

    async def check_once(
        self,
        now_utc: datetime | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any] | None:
        settings = self.db.get_notification_settings()
        if not settings.get("enabled"):
            return None

        try:
            tz = get_zoneinfo(settings.get("timezone", "UTC"))
            target_time = parse_hhmm(settings.get("time", "22:00"))
        except NotificationError as exc:
            logger.warning("Notification settings invalid: %s", exc)
            return None

        local_now = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
        today_str = local_now.date().isoformat()
        scheduled_dt = local_now.replace(
            hour=target_time.hour, minute=target_time.minute, second=0, microsecond=0
        )

        if local_now < scheduled_dt:
            return None

        if self.db.has_sent_notification_for_day(today_str):
            return None

        day = self.db.get_day(today_str)
        if settings.get("skip_if_logged", True) and day is not None and day["rating"] is not None:
            return None

        channel = settings.get("channel", "ntfy")
        try:
            detail = await send_notification(
                settings, today_str, is_test=False, http_client=http_client
            )
            return self.db.record_notification(today_str, channel, "sent", detail)
        except NotificationError as exc:
            logger.warning("Daily notification failed: %s", exc)
            return self.db.record_notification(today_str, channel, "error", str(exc))
