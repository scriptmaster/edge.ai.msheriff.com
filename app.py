"""Flask web UI and JSON API; inference remains explicitly admin controlled."""
import atexit
import hmac
import json
import logging
import os
import urllib.error
import urllib.request
from functools import wraps

from flask import Flask, g, jsonify, render_template, request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from auth import ADMIN_EMAIL, OTP_SECONDS, SESSION_SECONDS, AuthError, AuthStore
from model import ModelController, ModelError
from catalog import Catalog
from hf_models import HuggingFaceModels

SESSION_COOKIE = "__Host-edge-session"
CHALLENGE_COOKIE = "__Host-edge-challenge"


def send_code(code, config):
    token = config.get("SENDERMESH_API_KEY") or config.get("SENDERMESH_SUPER_ADMIN_TOKEN")
    if not token:
        raise AuthError("SenderMesh is not configured.", 503)
    payload = {
        "from": config.get("SENDERMESH_FROM_EMAIL") or "noreply@sendermesh.com",
        "to": ADMIN_EMAIL,
        "subject": "edge.ai.msheriff.com admin login code",
        "text": f"Your login code is {code}. It expires in 10 minutes. Do not share it.",
        "html": f"<p>Your login code is <strong>{code}</strong>.</p>"
                "<p>It expires in 10 minutes. Do not share it.</p>",
    }
    message = urllib.request.Request(
        "https://sendermesh.com/api/send", data=json.dumps(payload).encode(),
        headers={"X-API-Token": token, "Content-Type": "application/json",
                 "Accept": "application/json", "User-Agent": "edge.ai.msheriff.com"},
    )
    try:
        with urllib.request.urlopen(message, timeout=15) as response:
            if response.status != 200:
                raise AuthError("SenderMesh did not accept the code. Try again later.", 503)
    except (OSError, urllib.error.HTTPError):
        raise AuthError("SenderMesh could not send the code. Try again later.", 503) from None


def create_app(config=None, controller=None, sender=None):
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.config.update(
        PUBLIC_ORIGIN="https://edge.ai.msheriff.com",
        EDGE_AUTH_SECRET=os.environ.get("EDGE_AUTH_SECRET", ""),
        AUTH_DB=os.environ.get("EDGE_AUTH_DB", "/var/lib/edge-ai/auth.sqlite"),
        MAX_CONTENT_LENGTH=12_000,
        SENDERMESH_API_KEY=os.environ.get("SENDERMESH_API_KEY", ""),
        SENDERMESH_SUPER_ADMIN_TOKEN=os.environ.get("SENDERMESH_SUPER_ADMIN_TOKEN", ""),
        SENDERMESH_FROM_EMAIL=os.environ.get("SENDERMESH_FROM_EMAIL", ""),
    )
    if config:
        app.config.update(config)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    auth = AuthStore(app.config["AUTH_DB"], app.config["EDGE_AUTH_SECRET"])
    model = controller or Catalog(
        os.environ.get("EDGE_MODEL_BINARY", "/var/lib/edge-ai/runtime/llama-server"),
        os.environ.get("EDGE_MODEL_PATH", "/var/lib/edge-ai/models/SmolLM2-135M-Instruct-Q8_0.gguf"),
    )
    hf = HuggingFaceModels(os.environ.get("EDGE_STATE_DIR", "/var/lib/edge-ai"))
    app.extensions.update(edge_auth=auth, edge_model=model, edge_hf=hf)
    if controller is None:
        atexit.register(model.unload)

    @app.before_request
    def protect_request():
        if request.method == "POST":
            if request.headers.get("Origin") != app.config["PUBLIC_ORIGIN"]:
                raise AuthError("This request must come from this website.", 403)
            if not request.is_json:
                raise AuthError("Send an application/json request.", 415)
        g.admin = auth.session(request.cookies.get(SESSION_COOKIE))

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    def admin_only(function):
        @wraps(function)
        def protected(*args, **kwargs):
            if not g.admin:
                raise AuthError("Sign in as the administrator first.", 401)
            csrf = request.headers.get("X-CSRF-Token", "")
            if not hmac.compare_digest(csrf, g.admin["csrf"]):
                raise AuthError("Your session changed. Refresh and try again.", 403)
            return function(*args, **kwargs)
        return protected

    @app.errorhandler(AuthError)
    @app.errorhandler(ModelError)
    def controlled_error(error):
        response = jsonify(error=str(error))
        response.status_code = error.status
        if getattr(error, "retry_after", 0):
            response.headers["Retry-After"] = str(error.retry_after)
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.name), error.code

    @app.errorhandler(Exception)
    def unexpected_error(error):
        # Do not log request bodies, generated replies, codes, tokens or secrets.
        app.logger.error("request_failed category=%s", type(error).__name__)
        return jsonify(error="The request could not be completed."), 500

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/healthz")
    def health():
        return jsonify(status="ok")

    @app.get("/api/status")
    def status():
        return jsonify(model.status())

    @app.get("/api/auth/session")
    def session():
        return jsonify(admin=bool(g.admin), **(g.admin or {}))

    @app.post("/api/auth/request-code")
    def request_code():
        auth.limit("send-ip:" + auth.digest(request.remote_addr or ""), [(3600, 20)])
        payload = request.get_json()
        email = payload.get("email") if isinstance(payload, dict) else None
        if not isinstance(email, str) or email.strip().lower() != ADMIN_EMAIL:
            raise AuthError("Use the configured administrator email.")
        handle, code = auth.new_challenge()
        try:
            (sender or send_code)(code, app.config)
        except Exception:
            auth.discard_challenge(handle)
            raise
        response = jsonify(message="Code accepted by SenderMesh. Check your inbox.")
        response.set_cookie(CHALLENGE_COOKIE, handle, max_age=OTP_SECONDS,
                            secure=True, httponly=True, samesite="Strict", path="/")
        return response

    @app.post("/api/auth/verify")
    def verify():
        payload = request.get_json()
        code = payload.get("code", "") if isinstance(payload, dict) else ""
        if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
            raise AuthError("Enter the six-digit code.")
        token = auth.verify(request.cookies.get(CHALLENGE_COOKIE, ""), code)
        response = jsonify(admin=True, **auth.session(token))
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS,
                            secure=True, httponly=True, samesite="Strict", path="/")
        response.delete_cookie(CHALLENGE_COOKIE, secure=True, httponly=True,
                               samesite="Strict", path="/")
        return response

    @app.post("/api/auth/logout")
    @admin_only
    def logout():
        auth.logout(request.cookies.get(SESSION_COOKIE, ""))
        response = jsonify(admin=False)
        response.delete_cookie(SESSION_COOKIE, secure=True, httponly=True,
                               samesite="Strict", path="/")
        return response

    @app.get("/admin/model-speeds")
    def model_speed_report():
        if not g.admin:
            raise AuthError("Sign in as the administrator first.", 401)
        return render_template("model-speeds.html", models=model.catalog())

    @app.get("/api/model/catalog")
    def model_catalog():
        if not g.admin:
            raise AuthError("Sign in as the administrator first.", 401)
        return jsonify(models=model.catalog())

    @app.get("/api/models/search")
    def search_models():
        if not g.admin:
            raise AuthError("Sign in as the administrator first.", 401)
        return jsonify(models=hf.search(request.args.get("q", "")))

    @app.get("/api/models/files")
    def model_files():
        if not g.admin:
            raise AuthError("Sign in as the administrator first.", 401)
        return jsonify(hf.files(request.args.get("repo", "")))

    @app.get("/api/models/download")
    def download_status():
        if not g.admin:
            raise AuthError("Sign in as the administrator first.", 401)
        return jsonify(hf.status())

    @app.post("/api/models/download")
    @admin_only
    def download_model():
        payload = request.get_json()
        if not isinstance(payload, dict):
            raise AuthError("Choose a repository and GGUF file.")
        return jsonify(hf.start(payload.get("repo"), payload.get("filename"))), 202


    @app.post("/api/model/select")
    @admin_only
    def select_model():
        payload = request.get_json()
        return jsonify(model.select(payload.get("model") if isinstance(payload, dict) else None))

    @app.post("/api/model/load")
    @admin_only
    def load():
        return jsonify(model.load()), 202

    @app.post("/api/model/unload")
    @admin_only
    def unload():
        return jsonify(model.unload())

    @app.post("/api/chat")
    def chat():
        auth.limit("chat:" + auth.digest(request.remote_addr or ""), [(60, 10), (3600, 100)])
        payload = request.get_json()
        messages = payload.get("messages") if isinstance(payload, dict) else None
        if not isinstance(messages, list) or not 1 <= len(messages) <= 8:
            raise AuthError("Send between one and eight chat messages.")
        expected_role = "user"
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != expected_role:
                raise AuthError("Send alternating user and assistant messages.")
            content = message.get("content")
            if not isinstance(content, str) or not content.strip() or len(content) > 2000:
                raise AuthError("Each message must contain 1 to 2,000 characters.")
            expected_role = "assistant" if expected_role == "user" else "user"
        if messages[-1]["role"] != "user" or sum(len(m["content"]) for m in messages) > 4500:
            raise AuthError("Keep the conversation short and end with a user message.")
        return jsonify(model.reply(messages))

    return app


if __name__ == "__main__":
    from waitress import serve
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    serve(create_app(), host="127.0.0.1", port=5514, threads=4,
          connection_limit=64, channel_timeout=70, max_request_body_size=12_000)
