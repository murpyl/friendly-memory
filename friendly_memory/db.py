from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_NOTIFICATION_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "time": "22:00",
    "timezone": "America/Los_Angeles",
    "skip_if_logged": True,
    "base_url": "http://localhost:8000",
    "channel": "ntfy",
    "ntfy": {
        "server_url": "https://ntfy.sh",
        "topic": "",
        "token": "",
    },
    "discord": {
        "webhook_url": "",
        "bot_token": "",
        "channel_id": "",
        "allowed_user_id": "",
        "auto_sync_on_startup": True,
    },
    "telegram": {
        "bot_token": "",
        "chat_id": "",
    },
    "email": {
        "smtp_host": "",
        "smtp_port": 587,
        "username": "",
        "password": "",
        "from_email": "",
        "to_email": "",
        "use_tls": True,
    },
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(
        self, db_path: Path, *, default_base_url: str = "http://localhost:8000"
    ) -> None:
        self.db_path = db_path
        self.default_base_url = default_base_url
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_schema(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS days (
                    date TEXT PRIMARY KEY,
                    rating INTEGER CHECK (rating IS NULL OR (rating >= 1 AND rating <= 10)),
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY,
                    day_date TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (day_date) REFERENCES days(date) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_attachments_day_date
                    ON attachments(day_date);

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS notification_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    day_date TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    sent_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_notification_log_day_date
                    ON notification_log(day_date);

                CREATE TABLE IF NOT EXISTS discord_synced_messages (
                    message_id TEXT PRIMARY KEY,
                    day_date TEXT NOT NULL,
                    synced_at TEXT NOT NULL
                );
                """
            )

    def _attachments_for_dates(
        self, conn: sqlite3.Connection, dates: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        if not dates:
            return {}
        placeholders = ",".join("?" for _ in dates)
        rows = conn.execute(
            f"""
            SELECT id, day_date, filename, stored_name, content_type, size_bytes, created_at
            FROM attachments
            WHERE day_date IN ({placeholders})
            ORDER BY created_at ASC
            """,
            dates,
        ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            item = dict(row)
            item["url"] = f"/api/attachments/{item['id']}"
            grouped.setdefault(item["day_date"], []).append(item)
        return grouped

    def list_days(
        self, start: str | None = None, end: str | None = None
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start:
            clauses.append("date >= ?")
            params.append(start)
        if end:
            clauses.append("date <= ?")
            params.append(end)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT date, rating, notes, created_at, updated_at FROM days {where} ORDER BY date ASC",
                params,
            ).fetchall()
            dates = [r["date"] for r in rows]
            att_map = self._attachments_for_dates(conn, dates)
            result = []
            for r in rows:
                d = dict(r)
                d["attachments"] = att_map.get(d["date"], [])
                result.append(d)
            return result

    def get_day(self, day_date: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT date, rating, notes, created_at, updated_at FROM days WHERE date = ?",
                (day_date,),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["attachments"] = self._attachments_for_dates(conn, [day_date]).get(
                day_date, []
            )
            return d

    def upsert_day(self, day_date: str, rating: int, notes: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO days (date, rating, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(date) DO UPDATE SET
                    rating = excluded.rating,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (day_date, rating, notes, now, now),
            )
        return self.get_day(day_date)  # type: ignore[return-value]

    def delete_day(self, day_date: str) -> list[str]:
        """Deletes a day entry and returns stored_names of removed attachments."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT stored_name FROM attachments WHERE day_date = ?",
                (day_date,),
            ).fetchall()
            stored_names = [r["stored_name"] for r in rows]
            conn.execute("DELETE FROM days WHERE date = ?", (day_date,))
            return stored_names

    def add_attachment(
        self,
        attachment_id: str,
        day_date: str,
        filename: str,
        stored_name: str,
        content_type: str,
        size_bytes: int,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM days WHERE date = ?", (day_date,)
            ).fetchone()
            if not exists:
                # Auto-create an unrated placeholder day row so attachments can be saved before rating
                conn.execute(
                    """
                    INSERT INTO days (date, rating, notes, created_at, updated_at)
                    VALUES (?, NULL, '', ?, ?)
                    """,
                    (day_date, now, now),
                )
            conn.execute(
                """
                INSERT INTO attachments
                    (id, day_date, filename, stored_name, content_type, size_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attachment_id,
                    day_date,
                    filename,
                    stored_name,
                    content_type,
                    size_bytes,
                    now,
                ),
            )
        return {
            "id": attachment_id,
            "day_date": day_date,
            "filename": filename,
            "stored_name": stored_name,
            "content_type": content_type,
            "size_bytes": size_bytes,
            "created_at": now,
            "url": f"/api/attachments/{attachment_id}",
        }

    def get_attachment(self, attachment_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT id, day_date, filename, stored_name, content_type, size_bytes, created_at
                FROM attachments
                WHERE id = ?
                """,
                (attachment_id,),
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            item["url"] = f"/api/attachments/{item['id']}"
            return item

    def delete_attachment(self, attachment_id: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT stored_name FROM attachments WHERE id = ?",
                (attachment_id,),
            ).fetchone()
            if not row:
                return None
            stored_name = row["stored_name"]
            conn.execute("DELETE FROM attachments WHERE id = ?", (attachment_id,))
            return stored_name

    def get_stats(self, reference_date: date | None = None) -> dict[str, Any]:
        ref = reference_date or date.today()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT date, rating FROM days WHERE rating IS NOT NULL ORDER BY date DESC"
            ).fetchall()

        total_logged = len(rows)
        if total_logged == 0:
            return {
                "total_logged": 0,
                "average_all": None,
                "average_30d": None,
                "current_streak": 0,
                "best_streak": 0,
            }

        all_avg = round(sum(r["rating"] for r in rows) / total_logged, 2)
        ref_iso = ref.isoformat()
        cutoff_30 = (ref - timedelta(days=29)).isoformat()
        recent = [r["rating"] for r in rows if cutoff_30 <= r["date"] <= ref_iso]
        avg_30 = round(sum(recent) / len(recent), 2) if recent else None

        logged_dates = {r["date"] for r in rows}
        # Current streak counts consecutive days ending today (or yesterday if today isn't logged yet)
        cursor = ref if ref.isoformat() in logged_dates else ref - timedelta(days=1)
        current_streak = 0
        while cursor.isoformat() in logged_dates:
            current_streak += 1
            cursor -= timedelta(days=1)

        # Best streak
        sorted_dates = sorted(date.fromisoformat(d) for d in logged_dates)
        best_streak = 0
        run = 0
        prev: date | None = None
        for d in sorted_dates:
            if prev is not None and (d - prev).days == 1:
                run += 1
            else:
                run = 1
            best_streak = max(best_streak, run)
            prev = d

        return {
            "total_logged": total_logged,
            "average_all": all_avg,
            "average_30d": avg_30,
            "current_streak": current_streak,
            "best_streak": best_streak,
        }

    def get_notification_settings(self) -> dict[str, Any]:
        merged = json.loads(json.dumps(DEFAULT_NOTIFICATION_SETTINGS))
        merged["base_url"] = self.default_base_url
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'notifications'"
            ).fetchone()
            if not row:
                return merged
            stored = json.loads(row["value"])
            for k, v in stored.items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k].update(v)
                else:
                    merged[k] = v
            return merged

    def save_notification_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        current = self.get_notification_settings()
        for k, v in payload.items():
            if k not in DEFAULT_NOTIFICATION_SETTINGS:
                continue
            if isinstance(v, dict) and isinstance(current.get(k), dict):
                current[k].update(v)
            else:
                current[k] = v
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES ('notifications', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(current), now),
            )
        return current

    def has_sent_notification_for_day(self, day_date: str) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM notification_log WHERE day_date = ? AND status = 'sent' LIMIT 1",
                (day_date,),
            ).fetchone()
            return row is not None

    def record_notification(
        self, day_date: str, channel: str, status: str, detail: str = ""
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO notification_log (day_date, channel, status, detail, sent_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (day_date, channel, status, detail, now),
            )
            log_id = cur.lastrowid
        return {
            "id": log_id,
            "day_date": day_date,
            "channel": channel,
            "status": status,
            "detail": detail,
            "sent_at": now,
        }

    def list_notification_logs(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, day_date, channel, status, detail, sent_at
                FROM notification_log
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def is_discord_message_synced(self, message_id: str) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM discord_synced_messages WHERE message_id = ? LIMIT 1",
                (message_id,),
            ).fetchone()
            return row is not None

    def mark_discord_message_synced(self, message_id: str, day_date: str) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO discord_synced_messages (message_id, day_date, synced_at)
                VALUES (?, ?, ?)
                """,
                (message_id, day_date, now),
            )
