from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import date, datetime, timezone
from typing import Any

import httpx

from .calendar_image import render_month_calendar_png, render_year_heatmap_png
from .discord_sync import (
    CHANNEL_ID_RE,
    DISCORD_API_BASE,
    DiscordSyncError,
    compute_stats_from_days,
    fetch_discord_channel_days,
)
from .notifications import get_zoneinfo


def _rating_dot(rating: int) -> str:
    if rating >= 8:
        return "🟢"
    if rating >= 5:
        return "🟡"
    if rating >= 3:
        return "🟠"
    return "🔴"


def build_summary_embed(
    days_by_date: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    *,
    reference_date: date,
    recent_limit: int = 7,
) -> dict[str, Any]:
    avg_30 = f"{stats['average_30d']:.1f}/10" if stats.get("average_30d") is not None else "—"
    avg_all = f"{stats['average_all']:.1f}/10" if stats.get("average_all") is not None else "—"
    streak = stats.get("current_streak", 0)
    logged = stats.get("total_logged", 0)

    rated_days = sorted(
        (d for d in days_by_date.values() if d.get("rating") is not None),
        key=lambda d: d["date"],
        reverse=True,
    )[:recent_limit]

    lines = [
        f"**Logged:** {logged}  •  **30d Avg:** {avg_30}  •  **All-Time:** {avg_all}  •  **Streak:** {streak}d",
        "",
    ]
    if rated_days:
        lines.append("**Recent Days**")
        for item in rated_days:
            r = int(item["rating"])
            note = " ".join((item.get("notes") or "").split())
            if len(note) > 120:
                note = note[:119].rstrip() + "…"
            att_count = len(item.get("attachments") or [])
            att_suffix = f" ({att_count} file{'s' if att_count != 1 else ''})" if att_count else ""
            note_part = f" — {note}" if note else ""
            lines.append(f"{_rating_dot(r)} `{item['date']}` **{r}/10**{note_part}{att_suffix}")
    else:
        lines.append(
            "No days logged yet! Reply in this channel with e.g. `8/10 Great day!` (and optional photos)."
        )

    description = "\n".join(lines)[:4000]
    return {
        "title": f"Friendly Memory — {reference_date.strftime('%B %Y')}",
        "description": description,
        "color": 0x10B981,
        "image": {"url": "attachment://month-calendar.png"},
    }


async def post_discord_calendar_summary(
    bot_token: str,
    channel_id: str,
    *,
    tz_name: str = "America/Los_Angeles",
    allowed_user_id: str = "",
    reference_date: date | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> str:
    """Fetch Discord channel check-ins, render month + year PNGs, and post to Discord."""
    token = bot_token.strip()
    chan = channel_id.strip()
    if not token or not chan:
        raise DiscordSyncError("Discord Bot Token and Channel ID are required.")
    if not CHANNEL_ID_RE.match(chan):
        raise DiscordSyncError("Discord Channel ID must be a numeric snowflake ID.")

    tz = get_zoneinfo(tz_name)
    ref = reference_date or datetime.now(timezone.utc).astimezone(tz).date()

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=25.0)
    try:
        days = await fetch_discord_channel_days(
            token,
            chan,
            tz_name=tz_name,
            allowed_user_id=allowed_user_id,
            http_client=client,
        )
        stats = compute_stats_from_days(days, reference_date=ref)
        month_png = render_month_calendar_png(days, year=ref.year, month=ref.month)
        year_png = render_year_heatmap_png(days, year=ref.year, stats=stats)
        embed = build_summary_embed(days, stats, reference_date=ref)

        headers = {
            "Authorization": f"Bot {token}",
            "User-Agent": "FriendlyMemory/0.1",
        }
        payload = {
            "embeds": [embed],
            "attachments": [
                {"id": 0, "filename": "month-calendar.png"},
                {"id": 1, "filename": "year-heatmap.png"},
            ],
        }
        files = {
            "payload_json": (None, json.dumps(payload), "application/json"),
            "files[0]": ("month-calendar.png", month_png, "image/png"),
            "files[1]": ("year-heatmap.png", year_png, "image/png"),
        }
        resp = await client.post(
            f"{DISCORD_API_BASE}/channels/{chan}/messages",
            headers=headers,
            files=files,
        )
        if resp.status_code < 200 or resp.status_code >= 300:
            raise DiscordSyncError(
                f"Failed to post calendar summary to Discord (HTTP {resp.status_code})."
            )
        return f"Posted Discord calendar summary ({stats['total_logged']} logged day(s))."
    finally:
        if owns_client:
            await client.aclose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Post a color-coded Friendly Memory calendar image + recent notes to Discord."
    )
    parser.add_argument(
        "--timezone",
        default=os.environ.get("NOTIFICATION_TIMEZONE", "America/Los_Angeles"),
        help="IANA timezone (default: NOTIFICATION_TIMEZONE or America/Los_Angeles)",
    )
    args = parser.parse_args(argv)

    bot_token = (os.environ.get("DISCORD_BOT_TOKEN") or "").strip()
    channel_id = (os.environ.get("DISCORD_CHANNEL_ID") or "").strip()
    allowed_user_id = (os.environ.get("DISCORD_ALLOWED_USER_ID") or "").strip()
    try:
        detail = asyncio.run(
            post_discord_calendar_summary(
                bot_token,
                channel_id,
                tz_name=args.timezone,
                allowed_user_id=allowed_user_id,
            )
        )
        print(detail)
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
