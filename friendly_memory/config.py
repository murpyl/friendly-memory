from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path
    db_path: Path
    uploads_dir: Path
    host: str = "127.0.0.1"
    port: int = 8000
    max_upload_bytes: int = 25 * 1024 * 1024  # 25 MB per attachment

    @classmethod
    def from_env(
        cls,
        data_dir: Path | None = None,
        *,
        host: str | None = None,
        port: int | None = None,
    ) -> "AppConfig":
        resolved_dir = Path(
            data_dir
            or os.environ.get("FRIENDLY_MEMORY_DATA_DIR")
            or Path.cwd() / "data"
        ).resolve()
        uploads_dir = resolved_dir / "uploads"
        db_path = resolved_dir / "friendly_memory.db"
        resolved_host = host or os.environ.get("FRIENDLY_MEMORY_HOST", "127.0.0.1")
        resolved_port = (
            port if port is not None else int(os.environ.get("FRIENDLY_MEMORY_PORT", "8000"))
        )
        return cls(
            data_dir=resolved_dir,
            db_path=db_path,
            uploads_dir=uploads_dir,
            host=resolved_host,
            port=resolved_port,
        )

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
