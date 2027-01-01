from __future__ import annotations

import argparse
import os
from pathlib import Path

import uvicorn

from .app import create_app
from .config import AppConfig


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="friendly-memory",
        description="Run the Friendly Memory daily tracker web app and notification scheduler.",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("FRIENDLY_MEMORY_HOST", "127.0.0.1"),
        help="Host interface to bind (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("FRIENDLY_MEMORY_PORT", "8000")),
        help="Port to bind (default: 8000)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Directory for SQLite database and uploaded attachments (default: ./data)",
    )
    args = parser.parse_args()

    cfg = AppConfig.from_env(data_dir=args.data_dir, host=args.host, port=args.port)
    app = create_app(cfg, enable_scheduler=True)
    uvicorn.run(app, host=cfg.host, port=cfg.port)


if __name__ == "__main__":
    main()
