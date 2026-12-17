"""FastAPI web UI and JSON API; inference is explicitly admin controlled."""
import hmac
import json
import logging
import os
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from http import HTTPStatus
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from auth import ADMIN_EMAIL, OTP_SECONDS, SESSION_SECONDS, AuthError, AuthStore
from model import ModelError
from catalog import Catalog
from hf_models import HuggingFaceModels
from runtime_metrics import surreal_memory
from local_memory import LocalMemory

SESSION_COOKIE = "__Host-edge-session"
CHALLENGE_COOKIE = "__Host-edge-challenge"
logger = logging.getLogger(__name__)
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}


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



class RequestPolicyMiddleware:
    """Apply the existing security contract to every HTTP response.

    Bound the body while it is received, including chunked requests. Never log
    request bodies, model output, codes, cookies, or provider credentials.
    """
    def __init__(self, app, auth, config):
        self.app = app
        self.auth = auth
        self.config = config

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        received = 0
        response_started = False

        async def bounded_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.config["MAX_CONTENT_LENGTH"]:
                    raise HTTPException(413)
            return message

        async def secure_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = MutableHeaders(scope=message)
                for key, value in SECURITY_HEADERS.items():
                    headers[key] = value
            elif message["type"] == "http.response.body" and scope["method"] == "HEAD":
                message = {**message, "body": b""}
            await send(message)

        try:
            if request.method == "POST":
                if request.headers.get("origin") != self.config["PUBLIC_ORIGIN"]:
                    raise AuthError("This request must come from this website.", 403)
                media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if not (media == "application/json" or
                        (media.startswith("application/") and media.endswith("+json"))):
                    raise AuthError("Send an application/json request.", 415)
            scope.setdefault("state", {})["admin"] = await run_in_threadpool(
                self.auth.session, request.cookies.get(SESSION_COOKIE),
            )
            await self.app(scope, bounded_receive, secure_send)
        except (AuthError, ModelError) as error:
            await controlled_response(error)(scope, receive, secure_send)
        except HTTPException as error:
            await http_error_response(error)(scope, receive, secure_send)
        except Exception as error:
            logger.error("request_failed category=%s", type(error).__name__)
            if response_started:
                raise
            response = JSONResponse(
                {"error": "The request could not be completed."}, status_code=500,
            )
            await response(scope, receive, secure_send)


def controlled_response(error):
    headers = {}
    if getattr(error, "retry_after", 0):
        headers["Retry-After"] = str(error.retry_after)
    return JSONResponse({"error": str(error)}, status_code=error.status,
                        headers=headers)


def http_error_response(error):
    return JSONResponse({"error": HTTPStatus(error.status_code).phrase},
                        status_code=error.status_code, headers=error.headers)


async def request_json(request: Request):
    try:
        return await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400) from None


def create_app(config=None, controller=None, sender=None, memory_store=None):
    settings = {
        "PUBLIC_ORIGIN": "https://edge.ai.msheriff.com",
        "EDGE_AUTH_SECRET": os.environ.get("EDGE_AUTH_SECRET", ""),
        "AUTH_DB": os.environ.get("EDGE_AUTH_DB", "/var/lib/edge-ai/auth.sqlite"),
        "MAX_CONTENT_LENGTH": 12_000,
        "SENDERMESH_API_KEY": os.environ.get("SENDERMESH_API_KEY", ""),
        "SENDERMESH_SUPER_ADMIN_TOKEN": os.environ.get("SENDERMESH_SUPER_ADMIN_TOKEN", ""),
        "SENDERMESH_FROM_EMAIL": os.environ.get("SENDERMESH_FROM_EMAIL", ""),
    }
    for name in ["URL", "NAMESPACE", "DATABASE", "USERNAME", "PASSWORD"]:
        key = "EDGE_SURREALDB_" + name
        settings[key] = os.environ.get(key, "")
    if config:
        settings.update(config)
    auth = AuthStore(settings["AUTH_DB"], settings["EDGE_AUTH_SECRET"])
    model = controller or Catalog(
        os.environ.get("EDGE_MODEL_BINARY", "/var/lib/edge-ai/runtime/llama-server"),
        os.environ.get("EDGE_MODEL_PATH", "/var/lib/edge-ai/models/SmolLM2-135M-Instruct-Q8_0.gguf"),
    )
    hf = HuggingFaceModels(os.environ.get("EDGE_STATE_DIR", "/var/lib/edge-ai"))

    memory = memory_store or LocalMemory(settings)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await run_in_threadpool(model.unload)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None, redirect_slashes=False)
    app.state.config = settings
    app.state.services = {"edge_auth": auth, "edge_model": model, "edge_hf": hf, "edge_memory": memory}
    app.add_middleware(RequestPolicyMiddleware, auth=auth, config=settings)
    # Nginx overwrites these headers and connects over loopback. Trust no
    # other peer. Uvicorn's outer proxy handling is disabled below.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=["127.0.0.1", "::1"])
    root = Path(__file__).resolve().parent
    templates = Jinja2Templates(directory=root / "templates")
    static = StaticFiles(directory=root / "static")

    def require_admin(request: Request):
        if not request.state.admin:
            raise AuthError("Sign in as the administrator first.", 401)
        return request.state.admin

    def require_csrf(request: Request, admin=Depends(require_admin)):
        if not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), admin["csrf"]):
            raise AuthError("Your session changed. Refresh and try again.", 403)

    @app.exception_handler(AuthError)
    @app.exception_handler(ModelError)
    async def controlled_error(request, error):
        return controlled_response(error)

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        return http_error_response(error)

    @app.api_route("/", methods=["GET", "HEAD"])
    def index(request: Request):
        return templates.TemplateResponse(request=request, name="index.html")

    @app.api_route("/static/{filename:path}", methods=["GET", "HEAD"])
    async def static_file(request: Request, filename: str):
        return await static.get_response(filename, request.scope)

    @app.api_route("/healthz", methods=["GET", "HEAD"])
    def health():
        return {"status": "ok"}

    @app.api_route("/api/status", methods=["GET", "HEAD"])
    def status():
        return {**model.status(), **surreal_memory()}

    @app.api_route("/api/auth/session", methods=["GET", "HEAD"])
    def session(request: Request):
        return {"admin": bool(request.state.admin), **(request.state.admin or {})}

    def limit_send(request: Request):
        auth.limit("send-ip:" + auth.digest(request.client.host if request.client else ""), [(3600, 20)])

    def limit_chat(request: Request):
        auth.limit("chat:" + auth.digest(request.client.host if request.client else ""), [(60, 10), (3600, 100)])

    @app.post("/api/auth/request-code", dependencies=[Depends(limit_send)])
    def request_code(request: Request, payload=Depends(request_json)):
        email = payload.get("email") if isinstance(payload, dict) else None
        if not isinstance(email, str) or email.strip().lower() != ADMIN_EMAIL:
            raise AuthError("Use the configured administrator email.")
        handle, code = auth.new_challenge()
        try:
            (sender or send_code)(code, settings)
        except Exception:
            auth.discard_challenge(handle)
            raise
        response = JSONResponse({"message": "Code accepted by SenderMesh. Check your inbox."})
        response.set_cookie(CHALLENGE_COOKIE, handle, max_age=OTP_SECONDS,
                            secure=True, httponly=True, samesite="Strict", path="/")
        return response

    @app.post("/api/auth/verify")
    def verify(request: Request, payload=Depends(request_json)):
        code = payload.get("code", "") if isinstance(payload, dict) else ""
        if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
            raise AuthError("Enter the six-digit code.")
        token = auth.verify(request.cookies.get(CHALLENGE_COOKIE, ""), code)
        response = JSONResponse({"admin": True, **auth.session(token)})
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS,
                            secure=True, httponly=True, samesite="Strict", path="/")
        response.delete_cookie(CHALLENGE_COOKIE, secure=True, httponly=True,
                               samesite="Strict", path="/")
        return response

    @app.post("/api/auth/logout", dependencies=[Depends(require_csrf)])
    def logout(request: Request):
        auth.logout(request.cookies.get(SESSION_COOKIE, ""))
        response = JSONResponse({"admin": False})
        response.delete_cookie(SESSION_COOKIE, secure=True, httponly=True,
                               samesite="Strict", path="/")
        return response

    @app.api_route("/admin/model-speeds", methods=["GET", "HEAD"],
                   dependencies=[Depends(require_admin)])
    def model_speed_report(request: Request):
        return templates.TemplateResponse(request=request, name="model-speeds.html",
                                           context={"models": model.catalog()})

    @app.api_route("/api/model/catalog", methods=["GET", "HEAD"],
                   dependencies=[Depends(require_admin)])
    def model_catalog():
        return {"models": model.catalog()}

    @app.api_route("/api/models/search", methods=["GET", "HEAD"],
                   dependencies=[Depends(require_admin)])
    def search_models(request: Request):
        return {"models": hf.search(request.query_params.get("q", ""))}

    @app.api_route("/api/models/files", methods=["GET", "HEAD"],
                   dependencies=[Depends(require_admin)])
    def model_files(request: Request):
        return hf.files(request.query_params.get("repo", ""))

    @app.api_route("/api/models/download", methods=["GET", "HEAD"],
                   dependencies=[Depends(require_admin)])
    def download_status():
        return hf.status()

    @app.post("/api/models/download", dependencies=[Depends(require_csrf)])
    def download_model(payload=Depends(request_json)):
        if not isinstance(payload, dict):
            raise AuthError("Choose a repository and GGUF file.")
        return JSONResponse(hf.start(payload.get("repo"), payload.get("filename")),
                            status_code=202)

    @app.post("/api/model/select", dependencies=[Depends(require_csrf)])
    def select_model(payload=Depends(request_json)):
        return model.select(payload.get("model") if isinstance(payload, dict) else None)

    @app.post("/api/model/load", dependencies=[Depends(require_csrf)], status_code=202)
    def load():
        return model.load()

    @app.post("/api/model/unload", dependencies=[Depends(require_csrf)])
    def unload():
        return model.unload()

    @app.post("/api/memory/remember", dependencies=[Depends(require_csrf)],
              status_code=201)
    def remember_fact(payload=Depends(request_json)):
        auth.limit("memory-write", [(60, 20)])
        text = payload.get("text") if isinstance(payload, dict) else None
        return {"fact": memory.remember(text)}

    @app.api_route("/api/memory/recall", methods=["GET", "HEAD"],
                   dependencies=[Depends(require_admin)])
    def recall_facts(request: Request):
        auth.limit("memory-read", [(60, 60)])
        return {"hits": memory.recall(request.query_params.get("q", ""))}

    @app.post("/api/chat", dependencies=[Depends(limit_chat)])
    def chat(request: Request, payload=Depends(request_json)):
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
        return model.reply(messages)

    # Flask supplied HEAD and OPTIONS automatically. Keep those methods and
    # status codes instead of exposing new documentation or slash redirects.
    methods_by_path = {}
    for route in app.routes:
        methods_by_path.setdefault(route.path, set()).update(route.methods)

    def options_for(methods):
        def options():
            return Response(headers={"Allow": ", ".join(sorted(methods | {"OPTIONS"}))},
                            media_type="text/html")
        return options

    for path, methods in methods_by_path.items():
        app.add_api_route(path, options_for(methods), methods=["OPTIONS"],
                          include_in_schema=False)
    return app


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    uvicorn.run(create_app(), host="127.0.0.1", port=5514, workers=1,
                proxy_headers=False, server_header=False, access_log=False,
                limit_concurrency=64, timeout_keep_alive=70,
                timeout_graceful_shutdown=10)
