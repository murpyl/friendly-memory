from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from friendly_memory.app import create_app
from friendly_memory.config import AppConfig


def make_client(tmp_path: Path) -> TestClient:
    cfg = AppConfig.from_env(data_dir=tmp_path / "data")
    app = create_app(cfg, enable_scheduler=False)
    return TestClient(app)


def test_day_crud_and_stats(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    # Empty state
    r = client.get("/api/days")
    assert r.status_code == 200
    assert r.json()["days"] == []
    assert r.json()["stats"]["total_logged"] == 0

    # Unlogged day returns exists=False
    r = client.get("/api/days/2026-12-30")
    assert r.status_code == 200
    assert r.json()["exists"] is False
    assert r.json()["rating"] is None

    # Create two days
    r1 = client.put(
        "/api/days/2026-12-30",
        json={"rating": 8, "notes": "Great walk and dinner with friends."},
    )
    assert r1.status_code == 200
    assert r1.json()["rating"] == 8
    assert r1.json()["exists"] is True

    r2 = client.put(
        "/api/days/2026-12-31",
        json={"rating": 10, "notes": "Best New Year's Eve!"},
    )
    assert r2.status_code == 200
    assert r2.json()["rating"] == 10

    # List days
    r = client.get("/api/days")
    assert r.status_code == 200
    body = r.json()
    assert len(body["days"]) == 2
    assert body["stats"]["total_logged"] == 2
    assert body["stats"]["average_all"] == 9.0
    assert body["stats"]["best_streak"] == 2

    # Update day
    r_upd = client.put(
        "/api/days/2026-12-30",
        json={"rating": 9, "notes": "Actually even better than I thought."},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["rating"] == 9

    # Validation: out-of-range rating & bad date
    assert client.put("/api/days/2026-12-30", json={"rating": 11, "notes": ""}).status_code == 422
    assert client.put("/api/days/2026-12-30", json={"rating": 0, "notes": ""}).status_code == 422
    assert client.get("/api/days/not-a-date").status_code == 400

    # Delete day
    r_del = client.delete("/api/days/2026-12-30")
    assert r_del.status_code == 200
    assert client.get("/api/days/2026-12-30").json()["exists"] is False


def test_attachments_upload_download_delete(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    client.put("/api/days/2026-12-31", json={"rating": 9, "notes": "Photo day"})

    r_up = client.post(
        "/api/days/2026-12-31/attachments",
        files={"file": ("sunset.png", b"\x89PNG\r\n\x1a\nfakeimg", "image/png")},
    )
    assert r_up.status_code == 200
    att = r_up.json()
    assert att["filename"] == "sunset.png"
    assert att["content_type"] == "image/png"

    # Appears on day fetch
    day = client.get("/api/days/2026-12-31").json()
    assert len(day["attachments"]) == 1
    assert day["attachments"][0]["id"] == att["id"]

    # Download works
    r_dl = client.get(att["url"])
    assert r_dl.status_code == 200
    assert r_dl.content == b"\x89PNG\r\n\x1a\nfakeimg"

    # Delete attachment removes DB record and file
    r_rm = client.delete(f"/api/attachments/{att['id']}")
    assert r_rm.status_code == 200
    assert client.get(att["url"]).status_code == 404


def test_spa_routes_and_settings_api(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    # SPA routes return index.html
    for path in ["/", "/day/2026-12-31", "/settings"]:
        res = client.get(path)
        assert res.status_code == 200
        assert "Friendly Memory" in res.text

    # Default notification time is 22:00
    s = client.get("/api/settings/notifications").json()
    assert s["settings"]["time"] == "22:00"
    assert s["settings"]["enabled"] is False

    # Update notification settings
    u = client.put(
        "/api/settings/notifications",
        json={
            "enabled": True,
            "time": "21:30",
            "timezone": "America/New_York",
            "channel": "ntfy",
            "ntfy": {"topic": "my-test-topic"},
        },
    )
    assert u.status_code == 200
    updated = u.json()
    assert updated["settings"]["enabled"] is True
    assert updated["settings"]["time"] == "21:30"
    assert updated["settings"]["ntfy"]["topic"] == "my-test-topic"
    assert updated["next_scheduled"] is not None

    # Invalid time rejected
    bad = client.put("/api/settings/notifications", json={"time": "25:99"})
    assert bad.status_code == 400
