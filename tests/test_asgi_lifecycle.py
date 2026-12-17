"""ASGI-specific checks in addition to the unchanged HTTP regressions."""
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from app import create_app
from test_http_contract import ContractModel
from web_client import ORIGIN


class ASGILifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.model = ContractModel()
        self.app = create_app({
            "AUTH_DB": str(Path(self.tmp.name) / "auth.sqlite"),
            "EDGE_AUTH_SECRET": "asgi-lifecycle-test-only-" * 3,
        }, controller=self.model)

    def test_lifespan_unloads_model_on_shutdown(self):
        with TestClient(self.app, base_url=ORIGIN) as client:
            self.model.load()
            self.assertEqual(client.get("/api/status").json()["state"], "loaded")
        self.assertEqual(self.model.state, "unloaded")
        self.assertEqual(self.model.calls, ["load", "unload"])

    def test_streamed_body_limit_without_content_length(self):
        with TestClient(self.app, base_url=ORIGIN) as client:
            response = client.post("/api/chat",
                content=iter([b'{"padding":"', b"x" * 6000, b"x" * 6000, b'"}']),
                headers={"Origin": ORIGIN, "Content-Type": "application/json"})
            self.assertEqual(response.status_code, 413)
            self.assertEqual(response.json(), {"error": "Request Entity Too Large"})
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(self.model.calls, [])

    def test_only_loopback_proxy_can_change_rate_limit_identity(self):
        with TestClient(self.app, base_url=ORIGIN,
                        client=("127.0.0.1", 12345)) as client:
            headers = {"Origin": ORIGIN, "X-Forwarded-For": "203.0.113.9"}
            for _ in range(10):
                self.assertEqual(client.post("/api/chat", json={}, headers=headers).status_code, 400)
            self.assertEqual(client.post("/api/chat", json={}, headers=headers).status_code, 429)
            headers["X-Forwarded-For"] = "203.0.113.10"
            self.assertEqual(client.post("/api/chat", json={}, headers=headers).status_code, 400)
        with TestClient(self.app, base_url=ORIGIN,
                        client=("198.51.100.5", 12345)) as client:
            for index in range(10):
                headers = {"Origin": ORIGIN, "X-Forwarded-For": f"203.0.113.{index + 20}"}
                self.assertEqual(client.post("/api/chat", json={}, headers=headers).status_code, 400)
            headers["X-Forwarded-For"] = "203.0.113.99"
            self.assertEqual(client.post("/api/chat", json={}, headers=headers).status_code, 429)
