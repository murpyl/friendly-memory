from __future__ import annotations

import logging
import mimetypes
import os
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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
                raise DiscordSyncError(
                    f"Discord attachment download returned HTTP {resp.status_code}"
                )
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
        pre_sync_updated_at: dict[str, datetime | None] = {}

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

            # Download all attachments before mutating the database so a transient CDN
            # failure cleanly retries on the next sync without partial writes or duplicates.
            config.ensure_dirs()
            downloaded_files: list[tuple[str, str, str, int]] = []
            attachment_failed = False
            for att in raw_attachments:
                if not isinstance(att, dict):
                    continue
                att_url = str(att.get("url") or "")
                if not att_url:
                    continue
                try:
                    downloaded = await _download_attachment(
                        client,
                        att_url,
                        str(att.get("filename") or "attachment"),
                        att.get("content_type"),
                        config.uploads_dir,
                        config.max_upload_bytes,
                    )
                except (DiscordSyncError, httpx.HTTPError) as exc:
                    logger.warning("Transient error downloading Discord attachment: %s", exc)
                    attachment_failed = True
                    break
                if downloaded is not None:
                    downloaded_files.append(downloaded)

            if attachment_failed:
                for _, stored_name, _, _ in downloaded_files:
                    (config.uploads_dir / stored_name).unlink(missing_ok=True)
                continue

            existing = db.get_day(parsed.day_date)
            if parsed.day_date not in pre_sync_updated_at:
                pre_dt: datetime | None = None
                if existing and existing.get("rating") is not None and existing.get("updated_at"):
                    try:
                        pre_dt = datetime.fromisoformat(
                            str(existing["updated_at"]).replace("Z", "+00:00")
                        )
                    except ValueError:
                        pre_dt = None
                pre_sync_updated_at[parsed.day_date] = pre_dt

            msg_dt = datetime.fromisoformat(timestamp_str.replace("Z", "+00:00"))
            pre_dt = pre_sync_updated_at[parsed.day_date]
            existing_is_newer = pre_dt is not None and pre_dt > msg_dt

            if parsed.rating is not None:
                merged_notes = parsed.notes
                if existing and existing.get("notes") and parsed.notes:
                    if parsed.notes not in existing["notes"]:
                        merged_notes = f"{existing['notes']}\n{parsed.notes}"
                    else:
                        merged_notes = existing["notes"]
                elif existing and existing.get("notes") and not parsed.notes:
                    merged_notes = existing["notes"]
                final_rating = (
                    int(existing["rating"])
                    if existing_is_newer and existing is not None
                    else parsed.rating
                )
                db.upsert_day(parsed.day_date, final_rating, merged_notes)
            else:
                db.ensure_day_exists(parsed.day_date)
                if parsed.notes and existing and existing.get("rating") is not None:
                    if parsed.notes not in (existing.get("notes") or ""):
                        merged_notes = (
                            f"{existing['notes']}\n{parsed.notes}"
                            if existing.get("notes")
                            else parsed.notes
                        )
                        db.upsert_day(parsed.day_date, existing["rating"], merged_notes)

            for safe_name, stored_name, resolved_ct, size in downloaded_files:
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


def compute_stats_from_days(
    days_by_date: dict[str, dict[str, Any]],
    *,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Compute logged count, averages, and current streak from a days_by_date map."""
    rated = [
        (d, int(info["rating"]))
        for d, info in days_by_date.items()
        if info.get("rating") is not None
    ]
    rated.sort(key=lambda pair: pair[0])
    total_logged = len(rated)
    avg_all = round(sum(r for _, r in rated) / total_logged, 2) if total_logged else None

    ref = reference_date or date.today()
    ref_iso = ref.isoformat()
    cutoff_30 = (ref - timedelta(days=29)).isoformat()
    recent_ratings = [r for d, r in rated if cutoff_30 <= d <= ref_iso]
    avg_30 = round(sum(recent_ratings) / len(recent_ratings), 2) if recent_ratings else None

    logged_set = {d for d, _ in rated}
    streak = 0
    cursor = ref
    if cursor.isoformat() not in logged_set:
        cursor = cursor - timedelta(days=1)
    while cursor.isoformat() in logged_set:
        streak += 1
        cursor = cursor - timedelta(days=1)

    return {
        "total_logged": total_logged,
        "average_all": avg_all,
        "average_30d": avg_30,
        "current_streak": streak,
    }


async def fetch_discord_channel_days(
    bot_token: str,
    channel_id: str,
    *,
    tz_name: str = "America/Los_Angeles",
    allowed_user_id: str = "",
    max_messages: int = 500,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, dict[str, Any]]:
    """Read recent channel history directly from Discord REST API without SQLite."""
    token = bot_token.strip()
    chan = channel_id.strip()
    if not token or not chan:
        raise DiscordSyncError("Discord Bot Token and Channel ID are required.")
    if not CHANNEL_ID_RE.match(chan):
        raise DiscordSyncError("Discord Channel ID must be a numeric snowflake ID.")

    headers = {
        "Authorization": f"Bot {token}",
        "User-Agent": "FriendlyMemory/0.1",
    }
    url = f"{DISCORD_API_BASE}/channels/{chan}/messages"

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=20.0)
    raw_messages: list[dict[str, Any]] = []
    before_id: str | None = None
    try:
        while len(raw_messages) < max_messages:
            batch_limit = min(100, max_messages - len(raw_messages))
            params: dict[str, Any] = {"limit": batch_limit}
            if before_id:
                params["before"] = before_id
            resp = await client.get(url, headers=headers, params=params)
            if resp.status_code == 401:
                raise DiscordSyncError("Discord rejected the Bot Token (HTTP 401).")
            if resp.status_code == 403:
                raise DiscordSyncError(
                    "Bot lacks permission to read this channel (HTTP 403)."
                )
            if resp.status_code < 200 or resp.status_code >= 300:
                raise DiscordSyncError(f"Discord API returned HTTP {resp.status_code}.")
            batch = resp.json()
            if not isinstance(batch, list) or not batch:
                break
            raw_messages.extend(m for m in batch if isinstance(m, dict))
            if len(batch) < batch_limit:
                break
            before_id = str(batch[-1].get("id") or "")
            if not before_id:
                break
    finally:
        if owns_client:
            await client.aclose()

    days: dict[str, dict[str, Any]] = {}
    for msg in reversed(raw_messages):
        author = msg.get("author") or {}
        if author.get("bot") or msg.get("webhook_id"):
            continue
        if allowed_user_id and str(author.get("id") or "") != allowed_user_id:
            continue
        ts = str(msg.get("timestamp") or "")
        if not ts:
            continue
        raw_atts = msg.get("attachments") or []
        default_date = _message_local_date(ts, tz_name)
        parsed = parse_discord_message(
            str(msg.get("content") or ""),
            default_date=default_date,
            has_attachments=bool(raw_atts),
        )
        if parsed is None:
            continue
        entry = days.setdefault(
            parsed.day_date,
            {
                "date": parsed.day_date,
                "rating": None,
                "notes": "",
                "attachments": [],
                "message_id": "",
                "message_ids": [],
                "attachment_message_ids": [],
            },
        )
        msg_id = str(msg.get("id") or "")
        if msg_id and msg_id not in entry["message_ids"]:
            entry["message_ids"].append(msg_id)
        if parsed.rating is not None:
            entry["rating"] = parsed.rating
            if msg_id:
                entry["message_id"] = msg_id
        elif msg_id and not entry["message_id"]:
            entry["message_id"] = msg_id
        if parsed.notes:
            if entry["notes"] and parsed.notes not in entry["notes"]:
                entry["notes"] = f"{entry['notes']}\n{parsed.notes}"
            elif not entry["notes"]:
                entry["notes"] = parsed.notes
        added_att = False
        for att in raw_atts:
            if isinstance(att, dict) and att.get("url"):
                entry["attachments"].append(
                    {
                        "filename": str(att.get("filename") or "attachment"),
                        "url": str(att["url"]),
                    }
                )
                added_att = True
        if added_att and msg_id and msg_id not in entry["attachment_message_ids"]:
            entry["attachment_message_ids"].append(msg_id)
    return days
