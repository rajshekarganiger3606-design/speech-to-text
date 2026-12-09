"""Tests run with the fake (mock) STT engine and a throw-away SQLite file,
so they need no model download and no microphone."""
import os
import tempfile

import numpy as np
import pytest

_tmp = tempfile.mkdtemp()
os.environ["STT_BACKEND"] = "mock"
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # "with" runs startup (creates tables)
        yield c


def test_crud_flow(client):
    # Create
    r = client.post("/api/transcriptions", json={"title": "Hello", "text": "नमस्ते hello", "language": "hi+en"})
    assert r.status_code == 201
    tid = r.json()["id"]
    assert r.json()["source"] == "manual"

    # Read
    assert client.get(f"/api/transcriptions/{tid}").json()["text"] == "नमस्ते hello"

    # Update (partial)
    r = client.put(f"/api/transcriptions/{tid}", json={"title": "Renamed"})
    assert r.json()["title"] == "Renamed"
    assert r.json()["text"] == "नमस्ते hello"

    # List + search
    page = client.get("/api/transcriptions", params={"q": "renamed"}).json()
    assert page["total"] >= 1
    assert client.get("/api/transcriptions", params={"q": "zzz-nothing"}).json()["total"] == 0

    # Delete
    assert client.delete(f"/api/transcriptions/{tid}").status_code == 204
    assert client.get(f"/api/transcriptions/{tid}").status_code == 404


def test_pages_load(client):
    assert client.get("/").status_code == 200
    assert client.get("/dashboard").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}


def test_enhance_text_cleanup():
    from app.stt import enhance_text

    assert enhance_text("  hello   hello  world ") == "Hello world."
    assert enhance_text("नमस्ते world") == "नमस्ते world."
    assert enhance_text("hello!") == "Hello!"


def test_live_websocket_saves_transcription(client):
    sr = 16000
    t = np.arange(sr) / sr
    loud = (0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16).tobytes()  # 1 s "speech"

    with client.websocket_connect("/ws/transcribe") as ws:
        ws.send_json({"type": "start", "mode": "hi-en", "title": "WS test"})
        assert ws.receive_json()["type"] == "ready"
        ws.send_bytes(loud)
        ws.send_bytes(loud)
        ws.send_json({"type": "stop"})

        saved = None
        for _ in range(10):
            msg = ws.receive_json()
            if msg["type"] == "saved":
                saved = msg
                break
        assert saved is not None
        assert "Mock transcript" in saved["text"]

    row = client.get(f"/api/transcriptions/{saved['id']}").json()
    assert row["source"] == "live"
    assert row["title"] == "WS test"
    assert row["language"] == "hi+en"
    assert row["duration_seconds"] == 2.0
