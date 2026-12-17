"""Opt-in ASGI smoke test with the real B model and isolated test state."""
import secrets
import socket
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient

from app import create_app
from auth import ADMIN_EMAIL
from model import ModelController

root = Path(__file__).resolve().parents[1]
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    model_port = probe.getsockname()[1]
model = ModelController(
    root / ".runtime/llama-server",
    root / ".runtime/SmolLM2-135M-Instruct-Q8_0.gguf",
    port=model_port,
)
origin = "https://edge.ai.msheriff.com"
codes = []
with tempfile.TemporaryDirectory() as folder:
    app = create_app({
        "AUTH_DB": str(Path(folder) / "auth.sqlite"),
        "EDGE_AUTH_SECRET": secrets.token_urlsafe(48),
    }, controller=model, sender=lambda code, _: codes.append(code))
    with TestClient(app, base_url=origin) as client:
        def post(path, payload=None, csrf=None):
            headers = {"Origin": origin}
            if csrf:
                headers["X-CSRF-Token"] = csrf
            return client.post(path, json=payload or {}, headers=headers)

        assert client.get("/api/status").json()["state"] == "unloaded"
        assert post("/api/auth/request-code", {"email": ADMIN_EMAIL}).status_code == 200
        verified = post("/api/auth/verify", {"code": codes[-1]})
        assert verified.status_code == 200
        csrf = verified.json()["csrf"]
        for cycle in range(2):
            assert post("/api/model/load", csrf=csrf).status_code == 202
            deadline = time.monotonic() + 60
            while model.status()["state"] == "loading" and time.monotonic() < deadline:
                time.sleep(.1)
            assert model.status()["state"] == "loaded"
            if cycle == 0:
                response = post("/api/chat", {"messages": [
                    {"role": "user", "content": "What is the capital of France?"},
                ]})
                assert response.status_code == 200, response.status_code
                doc = response.json()
                assert set(doc) == {"paragraphs"}
                assert 1 <= len(doc["paragraphs"]) <= 2
                assert all(isinstance(p, str) and 0 < len(p) <= 450 for p in doc["paragraphs"])
                assert post("/api/model/unload", csrf=csrf).status_code == 200
                assert model.status()["model_bytes"] == 0
            else:
                # Leave this process loaded to verify lifespan shutdown cleanup.
                child = model.process
                assert child.poll() is None
    assert child.poll() is not None
    assert model.process is None
    assert model.status()["model_bytes"] == 0
print("Real-model ASGI login, load, JSON chat, unload, reload and shutdown passed.")
