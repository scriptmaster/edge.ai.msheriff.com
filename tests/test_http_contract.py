"""HTTP regressions established on Flask before the ASGI migration.

Assertions and fixtures must remain unchanged across the migration.
No email, provider download, production database, or real model is used.
"""
import concurrent.futures
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app import CHALLENGE_COOKIE, SESSION_COOKIE, create_app
from auth import ADMIN_EMAIL, AuthError, AuthStore
from model import ModelError
from web_client import ORIGIN, client_for, extensions_for


class ContractModel:
    def __init__(self):
        self.state = "unloaded"
        self.selected = "B"
        self.calls = []

    def status(self):
        return {"state": self.state, "model": "Model " + self.selected,
                "app_bytes": 100, "model_bytes": 0, "total_bytes": 100}

    def catalog(self):
        return [{"id": "B", "name": "private-test-model", "speed": {}}]

    def select(self, label):
        self.calls.append("select")
        if self.state != "unloaded":
            raise ModelError("Unload before selecting.", 409)
        if label not in ["A", "B"]:
            raise ModelError("Unknown model.", 400)
        self.selected = label
        return self.status()

    def load(self):
        self.calls.append("load")
        self.state = "loaded"
        return self.status()

    def unload(self):
        self.calls.append("unload")
        self.state = "unloaded"
        return self.status()

    def reply(self, messages):
        self.calls.append("reply")
        if self.state != "loaded":
            raise ModelError("The model is unloaded.")
        return {"paragraphs": ["A complete answer.", "Unicode: café 東京."]}


class HTTPContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.model = ContractModel()
        self.codes = []
        self.config = {
            "TESTING": True,
            "AUTH_DB": str(Path(self.tmp.name) / "auth.sqlite"),
            "EDGE_AUTH_SECRET": "http-contract-test-only-" * 3,
        }
        self.app = create_app(self.config, controller=self.model,
                              sender=lambda code, _: self.codes.append(code))
        self.client = client_for(self.app)
        self.addCleanup(self.client.close)

    def post(self, path, payload=None, csrf=None, **kwargs):
        headers = {"Origin": ORIGIN, **kwargs.pop("headers", {})}
        if csrf:
            headers["X-CSRF-Token"] = csrf
        return self.client.post(path, json=payload or {}, headers=headers,
                                **kwargs)

    def login(self):
        sent = self.post("/api/auth/request-code", {"email": ADMIN_EMAIL})
        self.assertEqual(sent.status_code, 200)
        verified = self.post("/api/auth/verify", {"code": self.codes[-1]})
        self.assertEqual(verified.status_code, 200)
        cookie = verified.headers["set-cookie"]
        for flag in [SESSION_COOKIE, "Secure", "HttpOnly", "SameSite=Strict"]:
            self.assertIn(flag, cookie)
        self.assertIsNone(self.client.get_cookie(CHALLENGE_COOKIE))
        return verified.json["csrf"]

    def test_pages_assets_and_headers(self):
        for path in ["/", "/healthz", "/api/status", "/api/auth/session",
                     "/static/chat.js", "/static/chat.css", "/static/icon.svg"]:
            with self.subTest(path=path):
                result = self.client.get(path)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers["cache-control"], "no-store")
                self.assertEqual(result.headers["x-content-type-options"], "nosniff")
                self.assertEqual(result.headers["x-frame-options"], "DENY")
                self.assertIn("frame-ancestors 'none'", result.headers["content-security-policy"])
        self.assertEqual(self.client.get("/healthz").json, {"status": "ok"})
        self.assertEqual(self.client.get("/api/auth/session").json, {"admin": False})
        self.assertEqual(self.model.calls, [])

    def test_unknown_paths_methods_head_and_options(self):
        for path in ["/absent", "/healthz/", "/docs", "/openapi.json",
                     "/static/absent.css"]:
            self.assertEqual(self.client.get(path).json, {"error": "Not Found"})
            self.assertEqual(self.client.get(path).status_code, 404)
        head = self.client.request("HEAD", "/healthz")
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.get_data(), b"")
        options = self.client.request("OPTIONS", "/api/chat")
        self.assertEqual(options.status_code, 200)
        self.assertEqual(set(options.headers["allow"].replace(" ", "").split(",")), {"POST", "OPTIONS"})
        method = self.client.request("PUT", "/healthz")
        self.assertEqual(method.status_code, 405)
        self.assertEqual(method.json, {"error": "Method Not Allowed"})

    def test_origin_content_type_malformed_and_large_json(self):
        missing = self.client.post("/api/chat", json={})
        self.assertEqual(missing.status_code, 403)
        foreign = self.client.post("/api/chat", data="x" * 13000,
                                   headers={"Origin": "https://foreign.test"})
        self.assertEqual(foreign.status_code, 403)
        nonjson = self.client.post("/api/chat", data="{}", headers={"Origin": ORIGIN})
        self.assertEqual(nonjson.status_code, 415)
        for content_type in ["application/json", "application/problem+json"]:
            malformed = self.client.post("/api/chat", data="{broken",
                headers={"Origin": ORIGIN, "Content-Type": content_type})
            self.assertEqual(malformed.status_code, 400)
            self.assertEqual(malformed.json, {"error": "Bad Request"})
        large = self.post("/api/chat", {"padding": "x" * 13000})
        self.assertEqual(large.status_code, 413)
        self.assertEqual(large.json, {"error": "Request Entity Too Large"})

    def test_private_endpoints_do_not_contact_provider(self):
        hf = extensions_for(self.app)["edge_hf"]
        with patch.object(hf, "search") as search, patch.object(hf, "files") as files:
            for path in ["/admin/model-speeds", "/api/model/catalog",
                         "/api/models/search?q=owner%2Fmodel",
                         "/api/models/files?repo=owner%2Fmodel", "/api/models/download"]:
                self.assertEqual(self.client.get(path).status_code, 401)
            search.assert_not_called()
            files.assert_not_called()
        for path in ["/api/model/load", "/api/model/unload", "/api/model/select",
                     "/api/models/download", "/api/auth/logout"]:
            self.assertEqual(self.post(path).status_code, 401)
        self.assertEqual(self.model.calls, [])

    def test_admin_selection_chat_logout_and_revocation(self):
        csrf = self.login()
        token = self.client.get_cookie(SESSION_COOKIE).value
        self.assertEqual(self.post("/api/model/select", {"model": "A"}, csrf).json["model"], "Model A")
        self.assertEqual(self.post("/api/model/load", csrf=csrf).status_code, 202)
        self.assertEqual(self.post("/api/model/select", {"model": "B"}, csrf).status_code, 409)
        self.assertEqual(self.post("/api/model/unload", csrf=csrf).status_code, 200)
        self.assertEqual(self.post("/api/model/select", {"model": "B"}, csrf).status_code, 200)
        self.post("/api/model/load", csrf=csrf)
        result = self.post("/api/chat", {"messages": [{"role": "user", "content": "Hello"}]})
        self.assertEqual(result.json, {"paragraphs": ["A complete answer.", "Unicode: café 東京."]})
        self.assertEqual(self.post("/api/auth/logout", csrf=csrf).json, {"admin": False})
        self.assertEqual(self.model.state, "loaded")
        self.client.set_cookie(SESSION_COOKIE, token)
        self.assertFalse(self.client.get("/api/auth/session").json["admin"])
        self.assertEqual(self.post("/api/model/load", csrf=csrf).status_code, 401)

    def test_authenticated_mutations_require_csrf(self):
        self.login()
        for path in ["/api/model/select", "/api/model/load", "/api/model/unload",
                     "/api/models/download", "/api/auth/logout"]:
            self.assertEqual(self.post(path).status_code, 403)
            self.assertEqual(self.post(path, csrf="wrong").status_code, 403)
        self.assertEqual(self.model.calls, [])

    def test_hf_queries_download_status_and_response_codes(self):
        csrf = self.login()
        hf = extensions_for(self.app)["edge_hf"]
        with patch.object(hf, "search", return_value=[{"repo": "owner/model"}]) as search:
            self.assertEqual(self.client.get("/api/models/search?q=one%20two").json,
                             {"models": [{"repo": "owner/model"}]})
            search.assert_called_once_with("one two")
        with patch.object(hf, "files", return_value={"files": []}) as files:
            self.assertEqual(self.client.get("/api/models/files?repo=owner%2Fmodel").json, {"files": []})
            files.assert_called_once_with("owner/model")
        with patch.object(hf, "start", return_value={"state": "downloading"}) as start:
            result = self.post("/api/models/download", {"repo": "owner/model", "filename": "small.gguf"}, csrf)
            self.assertEqual(result.status_code, 202)
            self.assertEqual(result.json, {"state": "downloading"})
            start.assert_called_once_with("owner/model", "small.gguf")
        self.assertEqual(self.client.get("/api/models/download").json, {"state": "idle"})
        self.assertEqual(self.client.get("/api/model/catalog").json["models"], self.model.catalog())

    def test_errors_remain_json_with_security_headers(self):
        for error, code, body in [(ModelError("Busy", 429), 429, "Busy"),
                                  (AuthError("Wait", 429, 17), 429, "Wait"),
                                  (RuntimeError("private failure detail"), 500, "The request could not be completed.")]:
            with patch.object(self.model, "status", side_effect=error):
                result = self.client.get("/api/status")
            self.assertEqual(result.status_code, code)
            self.assertEqual(result.json, {"error": body})
            self.assertEqual(result.headers["cache-control"], "no-store")
            if isinstance(error, AuthError):
                self.assertEqual(result.headers["retry-after"], "17")

    def test_rate_limit_persists_across_app_restart(self):
        self.model.state = "loaded"
        payload = {"messages": [{"role": "user", "content": "Hello"}]}
        for _ in range(10):
            self.assertEqual(self.post("/api/chat", payload).status_code, 200)
        other = create_app(self.config, controller=self.model)
        client = client_for(other)
        self.addCleanup(client.close)
        result = client.post("/api/chat", json=payload, headers={"Origin": ORIGIN})
        self.assertEqual(result.status_code, 429)
        self.assertGreater(int(result.headers["retry-after"]), 0)

    def test_static_conditional_request(self):
        first = self.client.get("/static/chat.js")
        self.assertEqual(first.status_code, 200)
        self.assertIn("etag", first.headers)
        result = self.client.get("/static/chat.js", headers={"If-None-Match": first.headers["etag"]})
        self.assertEqual(result.status_code, 304)
        self.assertEqual(result.get_data(), b"")
        self.assertEqual(result.headers["cache-control"], "no-store")

    def test_malformed_chat_still_consumes_rate_limit(self):
        for _ in range(10):
            result = self.client.post("/api/chat", data="{broken",
                headers={"Origin": ORIGIN, "Content-Type": "application/json"})
            self.assertEqual(result.status_code, 400)
        result = self.client.post("/api/chat", data="{broken",
            headers={"Origin": ORIGIN, "Content-Type": "application/json"})
        self.assertEqual(result.status_code, 429)

    def test_authentication_precedes_protected_body_parsing(self):
        for path in ["/api/model/select", "/api/models/download"]:
            result = self.client.post(path, data="{broken",
                headers={"Origin": ORIGIN, "Content-Type": "application/json"})
            self.assertEqual(result.status_code, 401)

    def test_real_server_is_responsive_while_model_waits(self):
        started, release = threading.Event(), threading.Event()
        def slow_reply(messages):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Test inference timed out")
            return {"paragraphs": ["Finished."]}
        self.model.reply = slow_reply
        if hasattr(self.app, "wsgi_app"):
            from waitress import create_server
            server = create_server(self.app, host="127.0.0.1", port=0, threads=4)
            port = server.effective_port
            run = server.run
            def stop():
                server.close()
                server.task_dispatcher.shutdown()
        else:
            import uvicorn
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(
                self.app, log_level="critical", access_log=False,
            ))
            run = lambda: server.run(sockets=[sock])
            def stop():
                server.should_exit = True
                sock.close()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{port}"
        try:
            with httpx.Client(base_url=url, timeout=3) as client:
                deadline = time.monotonic() + 5
                while True:
                    try:
                        if client.get("/healthz").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    if time.monotonic() > deadline:
                        self.fail("Server did not become ready")
                    time.sleep(.02)
                with concurrent.futures.ThreadPoolExecutor() as pool:
                    pending = pool.submit(client.post, "/api/chat",
                        json={"messages": [{"role": "user", "content": "Hi"}]},
                        headers={"Origin": ORIGIN})
                    self.assertTrue(started.wait(2))
                    self.assertEqual(client.get("/api/status").status_code, 200)
                    self.assertFalse(pending.done())
                    release.set()
                    self.assertEqual(pending.result(timeout=3).status_code, 200)
        finally:
            release.set()
            stop()
            thread.join(timeout=5)
