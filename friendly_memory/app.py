from __future__ import annotations

import mimetypes
import re
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import AppConfig
from .db import Database
from .notifications import (
    NotificationError,
    NotificationScheduler,
    get_zoneinfo,
    next_scheduled_iso,
    parse_hhmm,
    send_notification,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STATIC_DIR = Path(__file__).parent / "static"
SAFE_INLINE_MEDIA_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "image/avif",
        "application/pdf",
    }
)


def validate_date_str(day_date: str) -> str:
    if not DATE_RE.match(day_date):
        raise HTTPException(status_code=400, detail="Date must be YYYY-MM-DD.")
    try:
        date.fromisoformat(day_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid calendar date.") from exc
    return day_date


class DayUpsertRequest(BaseModel):
    rating: int = Field(..., ge=1, le=10)
    notes: str = Field(default="", max_length=10000)


class NotificationSettingsUpdate(BaseModel):
    enabled: bool | None = None
    time: str | None = None
    timezone: str | None = None
    skip_if_logged: bool | None = None
    base_url: str | None = None
    channel: str | None = None
    ntfy: dict[str, Any] | None = None
    discord: dict[str, Any] | None = None
    telegram: dict[str, Any] | None = None
    email: dict[str, Any] | None = None


def create_app(
    config: AppConfig | None = None,
    *,
    enable_scheduler: bool = True,
) -> FastAPI:
    cfg = config or AppConfig.from_env()
    cfg.ensure_dirs()
    db = Database(cfg.db_path, default_base_url=f"http://localhost:{cfg.port}")
    scheduler = NotificationScheduler(db)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if enable_scheduler:
            scheduler.start()
        try:
            yield
        finally:
            if enable_scheduler:
                await scheduler.stop()

    app = FastAPI(title="Friendly Memory", version="0.1.0", lifespan=lifespan)
    app.state.config = cfg
    app.state.db = db
    app.state.scheduler = scheduler

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/days")
    async def list_days(
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
    ) -> dict[str, Any]:
        if start:
            validate_date_str(start)
        if end:
            validate_date_str(end)
        days = db.list_days(start=start, end=end)
        return {"days": days, "stats": db.get_stats()}

    @app.get("/api/days/{day_date}")
    async def get_day(day_date: str) -> dict[str, Any]:
        validate_date_str(day_date)
        day = db.get_day(day_date)
        if not day:
            return {
                "date": day_date,
                "rating": None,
                "notes": "",
                "attachments": [],
                "exists": False,
            }
        return {**day, "exists": day["rating"] is not None}

    @app.put("/api/days/{day_date}")
    async def upsert_day(day_date: str, body: DayUpsertRequest) -> dict[str, Any]:
        validate_date_str(day_date)
        saved = db.upsert_day(day_date, body.rating, body.notes)
        return {**saved, "exists": True}

    @app.delete("/api/days/{day_date}")
    async def delete_day(day_date: str) -> dict[str, Any]:
        validate_date_str(day_date)
        removed_files = db.delete_day(day_date)
        for stored_name in removed_files:
            path = cfg.uploads_dir / stored_name
            if path.is_file():
                path.unlink(missing_ok=True)
        return {"deleted": True, "date": day_date}

    @app.post("/api/days/{day_date}/attachments")
    async def upload_attachment(
        day_date: str, file: UploadFile = File(...)
    ) -> dict[str, Any]:
        validate_date_str(day_date)
        raw_name = Path(file.filename or "attachment").name
        safe_ext = Path(raw_name).suffix[:16]
        attachment_id = uuid.uuid4().hex
        stored_name = f"{day_date}_{attachment_id}{safe_ext}"
        dest = cfg.uploads_dir / stored_name

        total_bytes = 0
        chunk_size = 64 * 1024
        try:
            with dest.open("wb") as out:
                while True:
                    chunk = await file.read(chunk_size)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > cfg.max_upload_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=f"File exceeds {cfg.max_upload_bytes // (1024 * 1024)} MB limit.",
                        )
                    out.write(chunk)
        except Exception:
            dest.unlink(missing_ok=True)
            raise

        content_type = (
            file.content_type
            or mimetypes.guess_type(raw_name)[0]
            or "application/octet-stream"
        )
        return db.add_attachment(
            attachment_id=attachment_id,
            day_date=day_date,
            filename=raw_name,
            stored_name=stored_name,
            content_type=content_type,
            size_bytes=total_bytes,
        )

    @app.get("/api/attachments/{attachment_id}")
    async def download_attachment(attachment_id: str) -> FileResponse:
        att = db.get_attachment(attachment_id)
        if not att:
            raise HTTPException(status_code=404, detail="Attachment not found.")
        file_path = cfg.uploads_dir / att["stored_name"]
        if not file_path.is_file():
            raise HTTPException(status_code=404, detail="Attachment file missing.")
        media_type = (att["content_type"] or "application/octet-stream").split(";")[0].strip().lower()
        disposition = "inline" if media_type in SAFE_INLINE_MEDIA_TYPES else "attachment"
        return FileResponse(
            path=file_path,
            media_type=media_type,
            filename=att["filename"],
            content_disposition_type=disposition,
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.delete("/api/attachments/{attachment_id}")
    async def delete_attachment(attachment_id: str) -> dict[str, Any]:
        stored_name = db.delete_attachment(attachment_id)
        if not stored_name:
            raise HTTPException(status_code=404, detail="Attachment not found.")
        file_path = cfg.uploads_dir / stored_name
        file_path.unlink(missing_ok=True)
        return {"deleted": True, "id": attachment_id}

    @app.get("/api/settings/notifications")
    async def get_notification_settings() -> dict[str, Any]:
        settings = db.get_notification_settings()
        return {
            "settings": settings,
            "next_scheduled": next_scheduled_iso(settings),
            "logs": db.list_notification_logs(limit=10),
        }

    @app.put("/api/settings/notifications")
    async def update_notification_settings(
        body: NotificationSettingsUpdate,
    ) -> dict[str, Any]:
        payload = body.model_dump(exclude_none=True)
        if "time" in payload:
            try:
                parse_hhmm(payload["time"])
            except NotificationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if "timezone" in payload:
            try:
                get_zoneinfo(payload["timezone"])
            except NotificationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if "channel" in payload and payload["channel"] not in {
            "ntfy",
            "discord",
            "telegram",
            "email",
        }:
            raise HTTPException(status_code=400, detail="Unsupported channel.")
        settings = db.save_notification_settings(payload)
        return {
            "settings": settings,
            "next_scheduled": next_scheduled_iso(settings),
            "logs": db.list_notification_logs(limit=10),
        }

    @app.post("/api/settings/notifications/test")
    async def test_notification() -> dict[str, Any]:
        settings = db.get_notification_settings()
        try:
            tz = get_zoneinfo(settings.get("timezone", "UTC"))
            today_str = datetime.now(timezone.utc).astimezone(tz).date().isoformat()
        except NotificationError:
            today_str = date.today().isoformat()
        channel = settings.get("channel", "ntfy")
        try:
            detail = await send_notification(settings, today_str, is_test=True)
            log = db.record_notification(today_str, channel, "test_sent", detail)
            return {"ok": True, "detail": detail, "log": log}
        except NotificationError as exc:
            db.record_notification(today_str, channel, "test_error", str(exc))
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found.")
        return FileResponse(STATIC_DIR / "index.html")

    return app
