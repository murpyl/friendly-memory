from __future__ import annotations

import logging
import mimetypes
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .config import AppConfig
from .db import Database
from .notifications import get_zoneinfo

logger = logging.getLogger(__name__)

DISCORD_API_BASE = "https://discord.com/api/v10"
CHANNEL_ID_RE = re.compile(r"^\d{5,32}$")
ALLOWED_ATTACHMENT_HOSTS = frozenset({"cdn.discordapp.com", "media.discordapp.net"})

# Matches optional leading YYYY-MM-DD, then a rating 1-10 (e.g. "8/10", "8", "10 -"),
# then optional separator and notes.
CHECKIN_RE = re.compile(
    r"^\s*(?:(?P<date>\d{4}-\d{2}-\d{2})\s+)?"
    r"(?P<rating>10|[1-9])(?:\s*/\s*10)?(?=$|\s|[:\-–—.,!?;])"
    r"(?:[\s:\-–—.,]+(?P<notes>.*))?$",
    re.DOTALL,
)
DATE_ONLY_RE = re.compile(r"^\s*(?P<date>\d{4}-\d{2}-\d{2})(?:\s+(?P<notes>.*))?$", re.DOTALL)


class DiscordSyncError(RuntimeError):
    """Raised when Discord API sync cannot complete."""


@dataclass(frozen=True)
class ParsedCheckin:
    day_date: str
    rating: int | None
    notes: str


def _message_local_date(timestamp_str: str, tz_name: str) -> str:
    # Discord timestamps are ISO-8601 UTC, e.g. "2026-12-31T06:15:00.123000+00:00" or "...Z"
    normalized = timestamp_str.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    tz = get_zoneinfo(tz_name)
    return dt.astimezone(tz).date().isoformat()


def parse_discord_message(
    content: str,
    *,
    default_date: str,
    has_attachments: bool = False,
) -> ParsedCheckin | None:
    """Parse a Discord message into a day check-in, or return None if unrelated."""
    text = (content or "").strip()
    if text:
        m = CHECKIN_RE.match(text)
        if m:
            explicit_date = m.group("date")
            if explicit_date:
                try:
                    datetime.strptime(explicit_date, "%Y-%m-%d")
                except ValueError:
                    return None
            rating = int(m.group("rating"))
            notes = (m.group("notes") or "").strip()
            return ParsedCheckin(
                day_date=explicit_date or default_date,
                rating=rating,
                notes=notes,
            )

        if has_attachments:
            dm = DATE_ONLY_RE.match(text)
            if dm:
                explicit_date = dm.group("date")
                try:
                    datetime.strptime(explicit_date, "%Y-%m-%d")
                    return ParsedCheckin(
                        day_date=explicit_date,
                        rating=None,
                        notes=(dm.group("notes") or "").strip(),
                    )
                except ValueError:
                    pass
            return ParsedCheckin(day_date=default_date, rating=None, notes=text)
        return None

    if has_attachments:
        return ParsedCheckin(day_date=default_date, rating=None, notes="")
    return None


def get_discord_sync_config(db: Database) -> dict[str, Any]:
    settings = db.get_notification_settings()
    discord_cfg = settings.get("discord") or {}
    return {
        "bot_token": (
            discord_cfg.get("bot_token") or os.environ.get("DISCORD_BOT_TOKEN", "")
        ).strip(),
        "channel_id": (
            discord_cfg.get("channel_id") or os.environ.get("DISCORD_CHANNEL_ID", "")
        ).strip(),
        "allowed_user_id": (
            discord_cfg.get("allowed_user_id")
            or os.environ.get("DISCORD_ALLOWED_USER_ID", "")
        ).strip(),
        "auto_sync_on_startup": bool(discord_cfg.get("auto_sync_on_startup", True)),
        "timezone": settings.get("timezone", "America/Los_Angeles"),
    }


def _is_safe_discord_attachment_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_ATTACHMENT_HOSTS


async def _download_attachment(
    client: httpx.AsyncClient,
    url: str,
    original_filename: str,
    content_type: str | None,
    uploads_dir: Path,
    max_bytes: int,
) -> tuple[str, str, str, int] | None:
    if not _is_safe_discord_attachment_url(url):
        logger.warning("Skipping attachment from unexpected host: %s", urlparse(url).hostname)
        return None

    safe_name = Path(original_filename or "attachment").name
    ext = Path(safe_name).suffix[:16]
    stored_name = f"{uuid.uuid4().hex}{ext}"
    dest = uploads_dir / stored_name
    size = 0

    try:
        async with client.stream("GET", url, follow_redirects=False) as resp:
            if resp.status_code < 200 or resp.status_code >= 300:
                logger.warning("Discord attachment download returned HTTP %s", resp.status_code)
                return None
            with dest.open("wb") as out:
                async for chunk in resp.aiter_bytes(64 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        out.close()
                        dest.unlink(missing_ok=True)
                        logger.warning("Skipping Discord attachment %s (> %d bytes)", safe_name, max_bytes)
                        return None
                    out.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    resolved_ct = (
        content_type
        or mimetypes.guess_type(safe_name)[0]
        or "application/octet-stream"
    )
    return safe_name, stored_name, resolved_ct, size


async def sync_discord_channel(
    db: Database,
    config: AppConfig,
    *,
    http_client: httpx.AsyncClient | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Fetch recent Discord channel messages and import check-ins + attachments."""
    sync_cfg = get_discord_sync_config(db)
    bot_token = sync_cfg["bot_token"]
    channel_id = sync_cfg["channel_id"]
    allowed_user_id = sync_cfg["allowed_user_id"]
    tz_name = sync_cfg["timezone"]

    if not bot_token or not channel_id:
        raise DiscordSyncError(
            "Discord Bot Token and Channel ID are required for Discord reply sync."
        )
    if not CHANNEL_ID_RE.match(channel_id):
        raise DiscordSyncError("Discord Channel ID must be a numeric snowflake ID.")

    headers = {
        "Authorization": f"Bot {bot_token}",
        "User-Agent": "FriendlyMemory/0.1",
    }
    url = f"{DISCORD_API_BASE}/channels/{channel_id}/messages"
    params = {"limit": max(1, min(int(limit), 100))}

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=20.0)
    try:
        resp = await client.get(url, headers=headers, params=params)
        if resp.status_code == 401:
            raise DiscordSyncError("Discord rejected the Bot Token (HTTP 401).")
        if resp.status_code == 403:
            raise DiscordSyncError(
                "Bot lacks permission to read this channel (HTTP 403). "
                "Enable View Channel, Read Message History, and Message Content Intent."
            )
        if resp.status_code < 200 or resp.status_code >= 300:
            raise DiscordSyncError(f"Discord API returned HTTP {resp.status_code}.")

        messages = resp.json()
        if not isinstance(messages, list):
            raise DiscordSyncError("Unexpected response format from Discord API.")

        # Process oldest -> newest so later edits/messages on the same day win naturally
        messages_chrono = list(reversed(messages))

        synced_messages = 0
        synced_attachments = 0
        skipped_messages = 0
        touched_days: set[str] = set()

        for msg in messages_chrono:
            if not isinstance(msg, dict):
                continue
            msg_id = str(msg.get("id") or "")
            if not msg_id or db.is_discord_message_synced(msg_id):
                continue

            author = msg.get("author") or {}
            if author.get("bot") or msg.get("webhook_id"):
                continue

            if allowed_user_id and str(author.get("id") or "") != allowed_user_id:
                continue

            raw_attachments = msg.get("attachments") or []
            timestamp_str = str(msg.get("timestamp") or "")
            if not timestamp_str:
                continue

            default_date = _message_local_date(timestamp_str, tz_name)
            parsed = parse_discord_message(
                str(msg.get("content") or ""),
                default_date=default_date,
                has_attachments=bool(raw_attachments),
            )
            if parsed is None:
                skipped_messages += 1
                continue

            existing = db.get_day(parsed.day_date)
            if parsed.rating is not None:
                merged_notes = parsed.notes
                if existing and existing.get("notes") and parsed.notes:
                    if parsed.notes not in existing["notes"]:
                        merged_notes = f"{existing['notes']}\n{parsed.notes}"
                    else:
                        merged_notes = existing["notes"]
                elif existing and existing.get("notes") and not parsed.notes:
                    merged_notes = existing["notes"]
                db.upsert_day(parsed.day_date, parsed.rating, merged_notes)
            else:
                db.ensure_day_exists(parsed.day_date)
                if parsed.notes and existing and existing.get("rating") is not None:
                    merged_notes = (
                        f"{existing['notes']}\n{parsed.notes}"
                        if existing.get("notes")
                        else parsed.notes
                    )
                    db.upsert_day(parsed.day_date, existing["rating"], merged_notes)

            config.ensure_dirs()
            for att in raw_attachments:
                if not isinstance(att, dict):
                    continue
                att_url = str(att.get("url") or "")
                if not att_url:
                    continue
                downloaded = await _download_attachment(
                    client,
                    att_url,
                    str(att.get("filename") or "attachment"),
                    att.get("content_type"),
                    config.uploads_dir,
                    config.max_upload_bytes,
                )
                if downloaded is not None:
                    safe_name, stored_name, resolved_ct, size = downloaded
                    db.add_attachment(
                        attachment_id=uuid.uuid4().hex,
                        day_date=parsed.day_date,
                        filename=safe_name,
                        stored_name=stored_name,
                        content_type=resolved_ct,
                        size_bytes=size,
                    )
                    synced_attachments += 1

            db.mark_discord_message_synced(msg_id, parsed.day_date)
            synced_messages += 1
            touched_days.add(parsed.day_date)

        return {
            "ok": True,
            "synced_messages": synced_messages,
            "synced_days": sorted(touched_days),
            "synced_attachments": synced_attachments,
            "skipped_messages": skipped_messages,
        }
    finally:
        if owns_client:
            await client.aclose()
