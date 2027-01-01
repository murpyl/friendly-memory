from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime, timezone
from typing import Any

from .discord_summary import post_discord_calendar_summary
from .notifications import NotificationError, get_zoneinfo, send_notification


def settings_from_env() -> dict[str, Any]:
    return {
        "channel": (os.environ.get("NOTIFICATION_CHANNEL") or "ntfy").strip().lower(),
        "timezone": (os.environ.get("NOTIFICATION_TIMEZONE") or "America/Los_Angeles").strip(),
        "base_url": (os.environ.get("APP_BASE_URL") or "http://localhost:8000").strip(),
        "ntfy": {
            "server_url": (os.environ.get("NTFY_SERVER_URL") or "https://ntfy.sh").strip(),
            "topic": (os.environ.get("NTFY_TOPIC") or "").strip(),
            "token": (os.environ.get("NTFY_TOKEN") or "").strip(),
        },
        "discord": {
            "webhook_url": (os.environ.get("DISCORD_WEBHOOK_URL") or "").strip(),
        },
        "telegram": {
            "bot_token": (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip(),
            "chat_id": (os.environ.get("TELEGRAM_CHAT_ID") or "").strip(),
        },
        "email": {
            "smtp_host": (os.environ.get("SMTP_HOST") or "").strip(),
            "smtp_port": int(os.environ.get("SMTP_PORT") or "587"),
            "username": (os.environ.get("SMTP_USERNAME") or "").strip(),
            "password": os.environ.get("SMTP_PASSWORD") or "",
            "from_email": (os.environ.get("SMTP_FROM_EMAIL") or "").strip(),
            "to_email": (os.environ.get("SMTP_TO_EMAIL") or "").strip(),
            "use_tls": (os.environ.get("SMTP_USE_TLS") or "true").strip().lower() != "false",
        },
    }


def _has_reminder_channel_configured(settings: dict[str, Any]) -> bool:
    channel = settings.get("channel", "ntfy")
    if channel == "ntfy":
        return bool((settings.get("ntfy") or {}).get("topic"))
    if channel == "discord":
        return bool((settings.get("discord") or {}).get("webhook_url"))
    if channel == "telegram":
        tg = settings.get("telegram") or {}
        return bool(tg.get("bot_token") and tg.get("chat_id"))
    if channel == "email":
        em = settings.get("email") or {}
        return bool(
            em.get("smtp_host")
            and (em.get("from_email") or em.get("username"))
            and em.get("to_email")
        )
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Send a daily Friendly Memory reminder using environment variables (for GitHub Actions or cron)."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Send immediately regardless of the current local hour.",
    )
    parser.add_argument(
        "--hour",
        type=int,
        default=int(os.environ.get("NOTIFICATION_HOUR") or "22"),
        help="Local hour (0-23) to send the reminder (default: 22 for 10pm).",
    )
    args = parser.parse_args(argv)
    if not (0 <= args.hour <= 23):
        print(
            f"Error: invalid reminder hour '{args.hour}'. Expected an integer between 0 and 23.",
            file=sys.stderr,
        )
        return 1

    settings = settings_from_env()
    try:
        tz = get_zoneinfo(settings["timezone"])
    except NotificationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    local_now = datetime.now(timezone.utc).astimezone(tz)
    if not args.force and local_now.hour != args.hour:
        print(
            f"Skipping: local time is {local_now.strftime('%H:%M %Z')} (target hour: {args.hour:02d}:00)."
        )
        return 0

    day_date = local_now.date().isoformat()
    bot_token = (os.environ.get("DISCORD_BOT_TOKEN") or "").strip()
    channel_id = (os.environ.get("DISCORD_CHANNEL_ID") or "").strip()
    has_discord_bot = bool(bot_token and channel_id)
    has_reminder = _has_reminder_channel_configured(settings)

    notif_failed = False
    if has_reminder or not has_discord_bot:
        try:
            detail = asyncio.run(send_notification(settings, day_date, is_test=args.force))
            print(detail)
        except NotificationError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            notif_failed = True

    summary_failed = False
    if has_discord_bot:
        allowed_user_id = (os.environ.get("DISCORD_ALLOWED_USER_ID") or "").strip()
        try:
            summary_detail = asyncio.run(
                post_discord_calendar_summary(
                    bot_token,
                    channel_id,
                    tz_name=settings["timezone"],
                    allowed_user_id=allowed_user_id,
                    reference_date=local_now.date(),
                )
            )
            print(summary_detail)
        except Exception as exc:
            print(f"Warning: Discord calendar summary failed: {exc}", file=sys.stderr)
            summary_failed = True

    if notif_failed or (not has_reminder and summary_failed):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
