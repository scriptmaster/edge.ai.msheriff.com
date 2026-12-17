"""Opt-in local database/API smoke test; saves and removes one unique fact."""
import hashlib
import os
import secrets
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.testclient import TestClient

from app import create_app
from auth import ADMIN_EMAIL
from local_memory import LocalMemory
from test_http_contract import ContractModel

config = {key: value for key, value in os.environ.items()
          if key.startswith("EDGE_SURREALDB_")}
required = ["URL", "NAMESPACE", "DATABASE", "USERNAME", "PASSWORD"]
if not all(config.get("EDGE_SURREALDB_" + name) for name in required):
    try:
        for line in Path("/var/www/keys/.env").read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.startswith("EDGE_SURREALDB_"):
                config.setdefault(key, value.strip().strip("\"'"))
    except OSError:
        raise SystemExit("Configure EDGE_SURREALDB_* settings before this opt-in test.") from None

store = LocalMemory(config)
text = "Integration check " + uuid.uuid4().hex + ": Alice was promoted to CTO."
key = hashlib.sha256(text.encode()).hexdigest()
origin = "https://edge.ai.msheriff.com"
codes = []
try:
    with tempfile.TemporaryDirectory() as folder:
        app = create_app({
            **config,
            "AUTH_DB": str(Path(folder) / "auth.sqlite"),
            "EDGE_AUTH_SECRET": secrets.token_urlsafe(48),
        }, controller=ContractModel(), sender=lambda code, _: codes.append(code))
        with TestClient(app, base_url=origin) as client:
            assert client.get("/api/memory/recall?q=Alice").status_code == 401
            sent = client.post("/api/auth/request-code", json={"email": ADMIN_EMAIL},
                               headers={"Origin": origin})
            assert sent.status_code == 200
            signed = client.post("/api/auth/verify", json={"code": codes[-1]},
                                 headers={"Origin": origin})
            assert signed.status_code == 200
            saved = client.post("/api/memory/remember", json={"text": text},
                headers={"Origin": origin, "X-CSRF-Token": signed.json()["csrf"]})
            assert saved.status_code == 201
            recalled = client.get("/api/memory/recall", params={"q": "What is Alice's role?"})
            assert recalled.status_code == 200
            assert any(row["text"] == text for row in recalled.json()["hits"])
            assert LocalMemory(config).remember(text)["id"] == saved.json()["fact"]["id"]
            assert any(row["text"] == text for row in LocalMemory(config).recall("Alice"))
            assert client.get("/api/status").json()["state"] == "unloaded"
    print("Real local SDK/API remember, recall, persistence, idempotency and privacy passed.")
finally:
    with store.connection() as db:
        db.query("DELETE type::record('fact', $key);", {"key": key}).execute()
