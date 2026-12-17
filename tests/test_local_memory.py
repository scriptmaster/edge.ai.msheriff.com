import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from app import create_app
from auth import ADMIN_EMAIL
from test_http_contract import ContractModel
from web_client import ORIGIN, client_for


class LocalMemoryTest(unittest.TestCase):
    def store(self):
        from local_memory import LocalMemory
        self.db = MagicMock()
        self.db.__enter__.return_value = self.db
        self.factory = MagicMock(return_value=self.db)
        return LocalMemory({
            "EDGE_SURREALDB_URL": "http://127.0.0.1:8777",
            "EDGE_SURREALDB_NAMESPACE": "edge_ai",
            "EDGE_SURREALDB_DATABASE": "memory",
            "EDGE_SURREALDB_USERNAME": "edge_ai",
            "EDGE_SURREALDB_PASSWORD": "unit-test-password-only",
        }, factory=self.factory)

    def test_remember_binds_text_and_returns_json_safe_fact(self):
        store = self.store()
        text = "Alice was promoted to CTO."
        self.db.query.return_value.first.return_value = [
            {"id": "fact:abc", "text": text, "updated_at": "2026-12-17"},
        ]
        result = store.remember(text)
        sql, params = self.db.query.call_args.args
        self.assertNotIn(text, sql)
        self.assertEqual(params["text"], text)
        self.assertEqual(len(params["key"]), 64)
        self.assertIn("alice", params["tokens"])
        self.assertEqual(result["text"], text)
        self.db.signin.assert_called_once_with({
            "namespace": "edge_ai", "database": "memory",
            "username": "edge_ai", "password": "unit-test-password-only",
        })

    def test_recall_uses_bound_keywords_and_bounded_results(self):
        store = self.store()
        self.db.query.return_value.first.return_value = [
            {"id": "fact:abc", "text": "Alice was promoted to CTO.", "score": 1},
        ]
        hits = store.recall("What is Alice's role?")
        sql, params = self.db.query.call_args.args
        self.assertEqual(params["terms"], ["alice", "role"])
        self.assertIn("LIMIT 10", sql)
        self.assertEqual(hits[0]["text"], "Alice was promoted to CTO.")

    def test_invalid_inputs_never_connect(self):
        from local_memory import MemoryStoreError
        store = self.store()
        for value in [None, {}, 123, " ", "x" * 2001]:
            with self.subTest(value=type(value).__name__), self.assertRaises(MemoryStoreError):
                store.remember(value)
        for value in [None, {}, " ", "x" * 501]:
            with self.assertRaises(MemoryStoreError):
                store.recall(value)
        self.factory.assert_not_called()

    def test_database_failure_is_sanitized(self):
        from local_memory import MemoryStoreError
        store = self.store()
        self.db.signin.side_effect = RuntimeError("private password and query detail")
        with self.assertRaises(MemoryStoreError) as raised:
            store.remember("Alice was promoted.")
        self.assertEqual(raised.exception.status, 503)
        self.assertNotIn("private", str(raised.exception))

    def test_unconfigured_store_fails_without_contacting_database(self):
        from local_memory import LocalMemory, MemoryStoreError
        factory = MagicMock()
        with self.assertRaises(MemoryStoreError):
            LocalMemory({}, factory=factory).remember("Alice is CTO.")
        factory.assert_not_called()


class MemoryAPITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.memory = MagicMock()
        self.memory.remember.return_value = {"id": "fact:one", "text": "Alice is CTO."}
        self.memory.recall.return_value = [{"id": "fact:one", "text": "Alice is CTO."}]
        self.model = ContractModel()
        self.codes = []
        app = create_app({
            "AUTH_DB": str(Path(self.tmp.name) / "auth.sqlite"),
            "EDGE_AUTH_SECRET": "memory-api-test-only-" * 3,
        }, controller=self.model, memory_store=self.memory,
           sender=lambda code, _: self.codes.append(code))
        self.client = client_for(app)
        self.addCleanup(self.client.close)

    def post(self, path, body, csrf=None):
        headers = {"Origin": ORIGIN}
        if csrf:
            headers["X-CSRF-Token"] = csrf
        return self.client.post(path, json=body, headers=headers)

    def login(self):
        self.post("/api/auth/request-code", {"email": ADMIN_EMAIL})
        return self.post("/api/auth/verify", {"code": self.codes[-1]}).json["csrf"]

    def test_memory_is_private_and_unauthenticated_calls_never_reach_db(self):
        self.assertEqual(self.post("/api/memory/remember", {"text": "Alice is CTO."}).status_code, 401)
        self.assertEqual(self.client.get("/api/memory/recall?q=Alice").status_code, 401)
        self.memory.remember.assert_not_called()
        self.memory.recall.assert_not_called()

    def test_admin_can_remember_and_recall_without_loading_model(self):
        csrf = self.login()
        self.assertEqual(self.post("/api/memory/remember", {"text": "Alice is CTO."}).status_code, 403)
        result = self.post("/api/memory/remember", {"text": "Alice is CTO."}, csrf)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json["fact"]["text"], "Alice is CTO.")
        recalled = self.client.get("/api/memory/recall?q=What%20is%20Alice%27s%20role%3F")
        self.assertEqual(recalled.status_code, 200)
        self.assertEqual(recalled.json["hits"][0]["text"], "Alice is CTO.")
        self.memory.recall.assert_called_once_with("What is Alice's role?")
        self.assertEqual(recalled.headers["cache-control"], "no-store")
        self.assertEqual(self.model.calls, [])

    def test_chat_does_not_implicitly_store_or_recall_memory(self):
        self.model.state = "loaded"
        result = self.post("/api/chat", {"messages": [{"role": "user", "content": "Hi"}]})
        self.assertEqual(result.status_code, 200)
        self.memory.remember.assert_not_called()
        self.memory.recall.assert_not_called()

    def test_memory_remember_requires_same_origin(self):
        csrf = self.login()
        result = self.client.post("/api/memory/remember", json={"text": "Alice is CTO."},
            headers={"Origin": "https://foreign.test", "X-CSRF-Token": csrf})
        self.assertEqual(result.status_code, 403)
        self.memory.remember.assert_not_called()
