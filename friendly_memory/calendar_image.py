from __future__ import annotations

import calendar
import io
from datetime import date, timedelta
from typing import Any

from PIL import Image, ImageDraw, ImageFont

SCORE_COLORS: dict[int, str] = {
    1: "#dc2626",
    2: "#ef4444",
    3: "#f97316",
    4: "#fb923c",
    5: "#facc15",
    6: "#bef264",
    7: "#86efac",
    8: "#4ade80",
    9: "#22c55e",
    10: "#15803d",
}

SCORE_TEXT_COLORS: dict[int, str] = {
    1: "#ffffff",
    2: "#ffffff",
    3: "#ffffff",
    4: "#0f172a",
    5: "#0f172a",
    6: "#0f172a",
    7: "#0f172a",
    8: "#0f172a",
    9: "#ffffff",
    10: "#ffffff",
}

BG_COLOR = "#0f172a"
PANEL_COLOR = "#111c33"
EMPTY_TILE_COLOR = "#1e293b"
BORDER_COLOR = "#334155"
TEXT_PRIMARY = "#f8fafc"
TEXT_MUTED = "#94a3b8"


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _truncate(text: str, max_chars: int) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 1)].rstrip() + "…"


def render_year_heatmap_png(
    days_by_date: dict[str, dict[str, Any]],
    *,
    year: int,
    stats: dict[str, Any] | None = None,
) -> bytes:
    """Render a color-coded 53x7 year heatmap PNG matching the web UI palette."""
    pad_x = 32
    left_label_w = 42
    top_header_h = 92
    cell = 15
    gap = 4
    step = cell + gap
    legend_h = 46

    jan1 = date(year, 1, 1)
    dec31 = date(year, 12, 31)
    # Sunday-first grid matching the web UI
    start_offset = (jan1.weekday() + 1) % 7
    grid_start = jan1 - timedelta(days=start_offset)
    total_days = (dec31 - grid_start).days + 1
    num_weeks = (total_days + 6) // 7

    width = pad_x * 2 + left_label_w + num_weeks * step - gap
    height = top_header_h + 7 * step - gap + legend_h + 20

    img = Image.new("RGB", (width, height), BG_COLOR)
    draw = ImageDraw.Draw(img)

    font_title = _load_font(22)
    font_sub = _load_font(13)
    font_label = _load_font(11)

    draw.text((pad_x, 20), f"Friendly Memory — {year}", fill=TEXT_PRIMARY, font=font_title)

    if stats:
        avg_30 = f"{stats['average_30d']:.1f}/10" if stats.get("average_30d") is not None else "—"
        avg_all = f"{stats['average_all']:.1f}/10" if stats.get("average_all") is not None else "—"
        streak = stats.get("current_streak", 0)
        logged = stats.get("total_logged", 0)
        summary = f"Logged: {logged}   •   30d avg: {avg_30}   •   All-time: {avg_all}   •   Streak: {streak}d"
        draw.text((pad_x, 50), summary, fill=TEXT_MUTED, font=font_sub)

    grid_x0 = pad_x + left_label_w
    grid_y0 = top_header_h

    # Weekday labels (Mon, Wed, Fri)
    for row_idx, label in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        y = grid_y0 + row_idx * step + 1
        draw.text((pad_x, y), label, fill=TEXT_MUTED, font=font_label)

    # Month labels + day tiles
    seen_months: set[int] = set()
    for week in range(num_weeks):
        for dow in range(7):
            d = grid_start + timedelta(days=week * 7 + dow)
            if d.year != year:
                continue
            x = grid_x0 + week * step
            y = grid_y0 + dow * step
            if d.day <= 7 and d.month not in seen_months and dow == 0:
                seen_months.add(d.month)
                draw.text(
                    (x, grid_y0 - 18),
                    calendar.month_abbr[d.month],
                    fill=TEXT_MUTED,
                    font=font_label,
                )
            elif d.month == 1 and d.day == 1 and 1 not in seen_months:
                seen_months.add(1)
                draw.text(
                    (x, grid_y0 - 18),
                    "Jan",
                    fill=TEXT_MUTED,
                    font=font_label,
                )

            entry = days_by_date.get(d.isoformat())
            rating = entry.get("rating") if entry else None
            fill = SCORE_COLORS.get(rating, EMPTY_TILE_COLOR) if rating is not None else EMPTY_TILE_COLOR
            draw.rounded_rectangle(
                [x, y, x + cell, y + cell],
                radius=3,
                fill=fill,
            )

    # Legend
    legend_y = grid_y0 + 7 * step + 14
    lx = grid_x0
    draw.text((lx, legend_y + 1), "1", fill=TEXT_MUTED, font=font_label)
    lx += 16
    for score in range(1, 11):
        draw.rounded_rectangle(
            [lx, legend_y, lx + 14, legend_y + 14],
            radius=3,
            fill=SCORE_COLORS[score],
        )
        lx += 18
    draw.text((lx + 2, legend_y + 1), "10", fill=TEXT_MUTED, font=font_label)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_month_calendar_png(
    days_by_date: dict[str, dict[str, Any]],
    *,
    year: int,
    month: int,
) -> bytes:
    """Render a color-coded month calendar PNG with ratings and short note snippets."""
    pad = 24
    header_h = 74
    dow_h = 26
    cell_w = 104
    cell_h = 76
    gap = 8

    cal = calendar.Calendar(firstweekday=6)  # Sunday first
    weeks = cal.monthdatescalendar(year, month)

    width = pad * 2 + 7 * cell_w + 6 * gap
    height = pad + header_h + dow_h + len(weeks) * cell_h + (len(weeks) - 1) * gap + pad

    img = Image.new("RGB", (width, height), BG_COLOR)
    draw = ImageDraw.Draw(img)

    font_title = _load_font(22)
    font_dow = _load_font(12)
    font_day = _load_font(13)
    font_score = _load_font(12)
    font_note = _load_font(10)

    month_name = f"{calendar.month_name[month]} {year}"
    draw.text((pad, pad), f"Friendly Memory — {month_name}", fill=TEXT_PRIMARY, font=font_title)

    dow_names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    dow_y = pad + header_h - 14
    for i, name in enumerate(dow_names):
        x = pad + i * (cell_w + gap)
        draw.text((x + 6, dow_y), name, fill=TEXT_MUTED, font=font_dow)

    grid_y0 = pad + header_h + dow_h - 12
    for row_idx, week in enumerate(weeks):
        for col_idx, d in enumerate(week):
            x = pad + col_idx * (cell_w + gap)
            y = grid_y0 + row_idx * (cell_h + gap)
            in_month = d.month == month
            entry = days_by_date.get(d.isoformat()) if in_month else None
            rating = entry.get("rating") if entry else None

            if not in_month:
                draw.rounded_rectangle(
                    [x, y, x + cell_w, y + cell_h],
                    radius=8,
                    fill="#0b1220",
                    outline="#1e293b",
                    width=1,
                )
                draw.text((x + 8, y + 6), str(d.day), fill="#475569", font=font_day)
                continue

            if rating is not None:
                bg = SCORE_COLORS[rating]
                fg = SCORE_TEXT_COLORS[rating]
                draw.rounded_rectangle(
                    [x, y, x + cell_w, y + cell_h],
                    radius=8,
                    fill=bg,
                )
                draw.text((x + 8, y + 6), str(d.day), fill=fg, font=font_day)
                draw.text((x + cell_w - 36, y + 7), f"{rating}/10", fill=fg, font=font_score)
                notes = (entry or {}).get("notes") or ""
                if notes.strip():
                    line1 = _truncate(notes, 16)
                    draw.text((x + 8, y + 32), line1, fill=fg, font=font_note)
                    rest = " ".join(notes.split())[15:].strip()
                    if rest:
                        draw.text((x + 8, y + 48), _truncate(rest, 16), fill=fg, font=font_note)
            else:
                draw.rounded_rectangle(
                    [x, y, x + cell_w, y + cell_h],
                    radius=8,
                    fill=EMPTY_TILE_COLOR,
                    outline=BORDER_COLOR,
                    width=1,
                )
                draw.text((x + 8, y + 6), str(d.day), fill=TEXT_MUTED, font=font_day)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
