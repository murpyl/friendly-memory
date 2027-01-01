from __future__ import annotations

import argparse
import os
import threading
import webbrowser
from datetime import date
from pathlib import Path

import uvicorn

from .app import AutoStopMonitor, create_app
from .config import AppConfig


def format_browser_host(host: str) -> str:
    if host == "0.0.0.0":
        return "127.0.0.1"
    if host == "::":
        return "[::1]"
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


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
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open today's check-in page in your default browser on startup.",
    )
    parser.add_argument(
        "--auto-stop",
        action="store_true",
        help="Automatically stop the server shortly after the last browser tab closes.",
    )
    args = parser.parse_args()

    cfg = AppConfig.from_env(data_dir=args.data_dir, host=args.host, port=args.port)
    server_holder: dict[str, uvicorn.Server] = {}

    def request_shutdown() -> None:
        srv = server_holder.get("server")
        if srv is not None:
            srv.should_exit = True

    monitor = AutoStopMonitor(on_shutdown=request_shutdown) if args.auto_stop else None
    app = create_app(cfg, enable_scheduler=True, auto_stop_monitor=monitor)
    server = uvicorn.Server(uvicorn.Config(app, host=cfg.host, port=cfg.port))
    server_holder["server"] = server

    if args.open:
        browser_host = format_browser_host(cfg.host)
        url = f"http://{browser_host}:{cfg.port}/day/{date.today().isoformat()}"
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()

    server.run()


if __name__ == "__main__":
    main()
