from pathlib import Path
from fastapi.testclient import TestClient


def test_health_endpoint(tmp_path: Path, monkeypatch) -> None:
    from app.main import create_app
    from app.settings import get_settings

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "app.sqlite3"))
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        body = client.get("/health").json()
        assert body == {"status": "ok"}
    finally:
        get_settings.cache_clear()
