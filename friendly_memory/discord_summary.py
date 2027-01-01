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


def _discord_jump_url(guild_id: str | None, channel_id: str | None, message_id: str | None) -> str | None:
    if not guild_id or not channel_id or not message_id:
        return None
    return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"


MAX_EMBED_DESCRIPTION_LEN = 4000
MAX_EXTRA_LINKS_PER_DAY = 3


def _format_day_attachments_and_extras(
    item: dict[str, Any],
    *,
    guild_id: str | None,
    channel_id: str | None,
    primary_msg_id: str | None,
) -> str:
    parts: list[str] = []
    att_count = len(item.get("attachments") or [])
    att_msg_ids = [
        str(m) for m in (item.get("attachment_message_ids") or []) if m and str(m) != primary_msg_id
    ]
    if att_count:
        file_word = "file" if att_count == 1 else "files"
        if guild_id and channel_id and len(att_msg_ids) == 1:
            att_url = _discord_jump_url(guild_id, channel_id, att_msg_ids[0])
            parts.append(f" ([{att_count} {file_word}]({att_url}))")
        elif guild_id and channel_id and len(att_msg_ids) > 1:
            shown = att_msg_ids[:MAX_EXTRA_LINKS_PER_DAY]
            links = ", ".join(
                f"[{idx}]({_discord_jump_url(guild_id, channel_id, mid)})"
                for idx, mid in enumerate(shown, start=1)
            )
            extra_count = len(att_msg_ids) - len(shown)
            more = f", +{extra_count} more" if extra_count > 0 else ""
            parts.append(f" ({att_count} {file_word}: {links}{more})")
        else:
            parts.append(f" ({att_count} {file_word})")

    linked_ids = {primary_msg_id, *att_msg_ids}
    other_msg_ids = [
        str(m) for m in (item.get("message_ids") or []) if m and str(m) not in linked_ids
    ]
    if guild_id and channel_id and other_msg_ids:
        shown_other = other_msg_ids[:MAX_EXTRA_LINKS_PER_DAY]
        extra_links = ", ".join(
            f"[+{idx}]({_discord_jump_url(guild_id, channel_id, mid)})"
            for idx, mid in enumerate(shown_other, start=1)
        )
        more_other = len(other_msg_ids) - len(shown_other)
        if more_other > 0:
            extra_links = f"{extra_links}, +{more_other} more"
        parts.append(f" [{extra_links}]")
    return "".join(parts)


def build_summary_embed(
    days_by_date: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    *,
    reference_date: date,
    recent_limit: int = 14,
    guild_id: str | None = None,
    channel_id: str | None = None,
) -> dict[str, Any]:
    avg_30 = f"{stats['average_30d']:.1f}/10" if stats.get("average_30d") is not None else "—"
    avg_all = f"{stats['average_all']:.1f}/10" if stats.get("average_all") is not None else "—"
    streak = stats.get("current_streak", 0)
    logged = stats.get("total_logged", 0)

    all_rated = sorted(
        (d for d in days_by_date.values() if d.get("rating") is not None),
        key=lambda d: d["date"],
        reverse=True,
    )
    rated_days = all_rated[:recent_limit]

    lines = [
        f"**Logged:** {logged}  •  **30d Avg:** {avg_30}  •  **All-Time:** {avg_all}  •  **Streak:** {streak}d",
    ]
    if all_rated:
        best = max(all_rated, key=lambda d: (int(d["rating"]), d["date"]))
        best_msg_id = best.get("message_id") or None
        best_url = _discord_jump_url(guild_id, channel_id, best_msg_id)
        best_date = f"[`{best['date']}`]({best_url})" if best_url else f"`{best['date']}`"
        best_extras = _format_day_attachments_and_extras(
            best,
            guild_id=guild_id,
            channel_id=channel_id,
            primary_msg_id=best_msg_id,
        )
        lines.append(f"**Best Day:** {best_date} (**{int(best['rating'])}/10**){best_extras}")
    lines.append("")

    if rated_days:
        header = (
            "**Recent Days** *(click a date to jump to the message & photos)*"
            if guild_id and channel_id
            else "**Recent Days**"
        )
        lines.append(header)
        current_len = len("\n".join(lines))
        omitted = 0
        for idx, item in enumerate(rated_days):
            r = int(item["rating"])
            note = " ".join((item.get("notes") or "").split())
            if len(note) > 120:
                note = note[:119].rstrip() + "…"
            note_part = f" — {note}" if note else ""
            primary_msg_id = item.get("message_id") or None
            jump_url = _discord_jump_url(guild_id, channel_id, primary_msg_id)
            date_label = f"[`{item['date']}`]({jump_url})" if jump_url else f"`{item['date']}`"
            extras = _format_day_attachments_and_extras(
                item,
                guild_id=guild_id,
                channel_id=channel_id,
                primary_msg_id=primary_msg_id,
            )
            line = f"{_rating_dot(r)} {date_label} **{r}/10**{note_part}{extras}"
            remaining_after = len(rated_days) - idx - 1
            footer_reserve = 32 if remaining_after > 0 else 0
            if current_len + 1 + len(line) + footer_reserve > MAX_EMBED_DESCRIPTION_LEN:
                # Try dropping the note before omitting the entire day line
                compact_line = f"{_rating_dot(r)} {date_label} **{r}/10**{extras}"
                if current_len + 1 + len(compact_line) + footer_reserve <= MAX_EMBED_DESCRIPTION_LEN:
                    line = compact_line
                else:
                    omitted = len(rated_days) - idx
                    break
            lines.append(line)
            current_len += 1 + len(line)
        if omitted > 0:
            lines.append(f"*…and {omitted} more recent day{'s' if omitted != 1 else ''}*")
    else:
        lines.append(
            "No days logged yet! Reply in this channel with e.g. `8/10 Great day!` (and optional photos)."
        )

    description = "\n".join(lines)
    return {
        "title": f"Friendly Memory — {reference_date.strftime('%B %Y')}",
        "description": description,
        "color": 0x10B981,
        "image": {"url": "attachment://month-calendar.png"},
    }


async def _fetch_guild_id(
    client: httpx.AsyncClient,
    channel_id: str,
    headers: dict[str, str],
) -> str | None:
    try:
        resp = await client.get(
            f"{DISCORD_API_BASE}/channels/{channel_id}",
            headers=headers,
        )
        if 200 <= resp.status_code < 300:
            data = resp.json()
            if isinstance(data, dict) and data.get("guild_id"):
                return str(data["guild_id"])
    except Exception:
        pass
    return None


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
        headers = {
            "Authorization": f"Bot {token}",
            "User-Agent": "FriendlyMemory/0.1",
        }
        guild_id = await _fetch_guild_id(client, chan, headers)
        stats = compute_stats_from_days(days, reference_date=ref)
        month_png = render_month_calendar_png(days, year=ref.year, month=ref.month)
        year_png = render_year_heatmap_png(days, year=ref.year, stats=stats)
        embed = build_summary_embed(
            days,
            stats,
            reference_date=ref,
            guild_id=guild_id,
            channel_id=chan,
        )
        year_embed = {
            "title": f"{ref.year} Year Heatmap",
            "color": 0x10B981,
            "image": {"url": "attachment://year-heatmap.png"},
        }
        payload = {
            "embeds": [embed, year_embed],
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
