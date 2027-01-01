from __future__ import annotations

import argparse
import asyncio
import io
import logging
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands

from .calendar_image import SCORE_COLORS, render_month_calendar_png, render_year_heatmap_png
from .config import AppConfig
from .db import Database
from .discord_summary import build_summary_embed
from .discord_sync import (
    get_discord_sync_config,
    parse_discord_message,
    sync_discord_channel,
)
from .notifications import get_zoneinfo

logger = logging.getLogger(__name__)


def _hex_to_int(color_hex: str) -> int:
    return int(color_hex.lstrip("#"), 16)


def _days_map(db: Database) -> dict[str, dict[str, Any]]:
    return {d["date"]: d for d in db.list_days()}


def build_day_embed(day: dict[str, Any] | None, day_date: str) -> discord.Embed:
    if not day or day.get("rating") is None:
        return discord.Embed(
            title=f"Friendly Memory — {day_date}",
            description="No rating logged for this day yet. Reply in the channel with e.g. `8/10 your notes`.",
            color=0x475569,
        )
    rating = int(day["rating"])
    color = _hex_to_int(SCORE_COLORS.get(rating, "#10b981"))
    notes = (day.get("notes") or "").strip() or "_No notes written._"
    embed = discord.Embed(
        title=f"{day_date} — {rating}/10",
        description=notes[:4000],
        color=color,
    )
    attachments = day.get("attachments") or []
    if attachments:
        embed.set_footer(text=f"{len(attachments)} attachment(s)")
    return embed


class FriendlyMemoryBot(discord.Client):
    def __init__(
        self,
        *,
        db: Database,
        config: AppConfig,
        channel_id: int | None,
        allowed_user_id: str = "",
        tz_name: str = "America/Los_Angeles",
    ) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self.db = db
        self.config = config
        self.channel_id = channel_id
        self.allowed_user_id = allowed_user_id
        self.tz_name = tz_name
        self._sync_lock = asyncio.Lock()
        self.tree = app_commands.CommandTree(self)
        self._register_commands()

    def _today(self) -> date:
        tz = get_zoneinfo(self.tz_name)
        return datetime.now(timezone.utc).astimezone(tz).date()

    def _is_authorized(self, user_id: int) -> bool:
        return not self.allowed_user_id or str(user_id) == self.allowed_user_id

    def _is_authorized_interaction(self, interaction: discord.Interaction) -> bool:
        if not self._is_authorized(interaction.user.id):
            return False
        if self.channel_id and interaction.channel_id != self.channel_id:
            return False
        return True

    def _register_commands(self) -> None:
        @self.tree.command(name="calendar", description="Show your color-coded year heatmap")
        @app_commands.describe(year="Year to display (default: current year)")
        async def calendar_cmd(
            interaction: discord.Interaction, year: int | None = None
        ) -> None:
            if not self._is_authorized_interaction(interaction):
                await interaction.response.send_message("Not authorized in this channel.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True)
            target_year = year or self._today().year
            days = _days_map(self.db)
            stats = self.db.get_stats(reference_date=self._today())
            png = render_year_heatmap_png(days, year=target_year, stats=stats)
            file = discord.File(io.BytesIO(png), filename=f"calendar-{target_year}.png")
            await interaction.followup.send(file=file, ephemeral=True)

        @self.tree.command(name="month", description="Show a color-coded month calendar with notes")
        @app_commands.describe(
            year="Year (default: current year)",
            month="Month 1-12 (default: current month)",
        )
        async def month_cmd(
            interaction: discord.Interaction,
            year: int | None = None,
            month: int | None = None,
        ) -> None:
            if not self._is_authorized_interaction(interaction):
                await interaction.response.send_message("Not authorized in this channel.", ephemeral=True)
                return
            today = self._today()
            target_year = year or today.year
            target_month = month or today.month
            if not (1 <= target_month <= 12):
                await interaction.response.send_message(
                    "Month must be between 1 and 12.", ephemeral=True
                )
                return
            await interaction.response.defer(ephemeral=True)
            days = _days_map(self.db)
            png = render_month_calendar_png(days, year=target_year, month=target_month)
            file = discord.File(
                io.BytesIO(png), filename=f"month-{target_year}-{target_month:02d}.png"
            )
            await interaction.followup.send(file=file, ephemeral=True)

        @self.tree.command(name="day", description="View rating, notes, and attachments for a day")
        @app_commands.describe(day_date="Date in YYYY-MM-DD format (default: today)")
        async def day_cmd(
            interaction: discord.Interaction, day_date: str | None = None
        ) -> None:
            if not self._is_authorized_interaction(interaction):
                await interaction.response.send_message("Not authorized in this channel.", ephemeral=True)
                return
            target = (day_date or self._today().isoformat()).strip()
            try:
                date.fromisoformat(target)
            except ValueError:
                await interaction.response.send_message(
                    "Please use `YYYY-MM-DD` format (e.g. `2026-12-31`).", ephemeral=True
                )
                return
            await interaction.response.defer(ephemeral=True)
            day = self.db.get_day(target)
            embed = build_day_embed(day, target)
            files: list[discord.File] = []
            if day:
                for att in (day.get("attachments") or [])[:4]:
                    path = self.config.uploads_dir / att["stored_name"]
                    if path.is_file():
                        files.append(discord.File(path, filename=att["filename"]))
            await interaction.followup.send(embed=embed, files=files, ephemeral=True)

        @self.tree.command(name="recent", description="Show your recent logged days and notes")
        @app_commands.describe(count="Number of recent days to show (1-25, default: 7)")
        async def recent_cmd(
            interaction: discord.Interaction, count: int = 7
        ) -> None:
            if not self._is_authorized_interaction(interaction):
                await interaction.response.send_message("Not authorized in this channel.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True)
            clamped = max(1, min(count, 25))
            today = self._today()
            days = _days_map(self.db)
            stats = self.db.get_stats(reference_date=today)
            raw_embed = build_summary_embed(
                days, stats, reference_date=today, recent_limit=clamped
            )
            raw_embed.pop("image", None)
            embed = discord.Embed.from_dict(raw_embed)
            await interaction.followup.send(embed=embed, ephemeral=True)

        @self.tree.command(name="stats", description="Show your streak and rating averages")
        async def stats_cmd(interaction: discord.Interaction) -> None:
            if not self._is_authorized_interaction(interaction):
                await interaction.response.send_message("Not authorized in this channel.", ephemeral=True)
                return
            stats = self.db.get_stats(reference_date=self._today())
            avg_30 = f"{stats['average_30d']:.1f}/10" if stats.get("average_30d") is not None else "—"
            avg_all = f"{stats['average_all']:.1f}/10" if stats.get("average_all") is not None else "—"
            embed = discord.Embed(
                title="Friendly Memory Stats",
                description=(
                    f"**Days Logged:** {stats['total_logged']}\n"
                    f"**30-Day Average:** {avg_30}\n"
                    f"**All-Time Average:** {avg_all}\n"
                    f"**Current Streak:** {stats['current_streak']} day(s)"
                ),
                color=0x10B981,
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)

    async def setup_hook(self) -> None:
        await self.tree.sync()

    async def on_ready(self) -> None:
        logger.info("Friendly Memory bot logged in as %s", self.user)
        try:
            async with self._sync_lock:
                await sync_discord_channel(self.db, self.config)
        except Exception as exc:
            logger.warning("Initial Discord sync skipped/failed: %s", exc)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.webhook_id:
            return
        if self.channel_id and message.channel.id != self.channel_id:
            return
        if not self._is_authorized(message.author.id):
            return

        default_date = message.created_at.astimezone(
            get_zoneinfo(self.tz_name)
        ).date().isoformat()
        parsed = parse_discord_message(
            message.content,
            default_date=default_date,
            has_attachments=bool(message.attachments),
        )
        if parsed is None:
            return

        try:
            async with self._sync_lock:
                await sync_discord_channel(self.db, self.config, limit=10)
            await message.add_reaction("✅")
        except Exception as exc:
            logger.warning("Failed to record Discord message %s: %s", message.id, exc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="friendly-memory-bot",
        description="Run the interactive Friendly Memory Discord bot (/calendar, /month, /day, /recent, /stats).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Directory for SQLite database and uploaded attachments (default: ./data)",
    )
    args = parser.parse_args(argv)

    cfg = AppConfig.from_env(data_dir=args.data_dir)
    cfg.ensure_dirs()
    db = Database(cfg.db_path)
    sync_cfg = get_discord_sync_config(db)

    bot_token = sync_cfg["bot_token"]
    channel_id_str = sync_cfg["channel_id"]
    if not bot_token:
        print(
            "Error: DISCORD_BOT_TOKEN (or saved Discord Bot Token in settings) is required.",
            file=sys.stderr,
        )
        return 1

    channel_id = int(channel_id_str) if channel_id_str.isdigit() else None
    bot = FriendlyMemoryBot(
        db=db,
        config=cfg,
        channel_id=channel_id,
        allowed_user_id=sync_cfg["allowed_user_id"],
        tz_name=sync_cfg["timezone"],
    )
    bot.run(bot_token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
