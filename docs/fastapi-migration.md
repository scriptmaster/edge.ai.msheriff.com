# FastAPI and Uvicorn migration

The application now uses native FastAPI/ASGI and a single Uvicorn process.
The model catalog, inference workers, authentication store, frontend, Nginx
routes, model files, and protected configuration retain their existing roles.

The HTTP interface preserves administrator email OTP, challenge/session cookie
flags, session persistence and revocation, exact-Origin and CSRF checks,
persistent request limits, JSON errors, security headers, model selection and
load/unload, chat JSON, private model catalog and speed report, Hugging Face
search/download endpoints, and static file conditional requests. Request bodies
remain bounded to 12,000 bytes, including streamed bodies. Automatic HEAD and
OPTIONS behavior is retained; slash redirects and public API docs are disabled.

SQLite, email delivery, provider requests, template rendering, and model work
run in worker threads. The event loop handles request I/O. The existing model
generation gate continues to permit one inference at a time. Lifespan shutdown
unloads the model. Forwarded client addresses are accepted only from loopback
proxies; the supplied Nginx site overwrites the forwarded headers.

## Verification on 2026-12-17

- All 59 shared tests passed on the unchanged Flask/Waitress application before
  migration, along with both JavaScript syntax checks and the UI behavior check.
- The same 59 tests passed on FastAPI/Uvicorn. SHA-256 checks verified that the
  shared test files and HTTP test adapter were unchanged during migration.
- Three additional native ASGI tests verify shutdown cleanup, streamed request
  size enforcement, and trusted versus untrusted forwarded client addresses.
- A clean environment installed from the pinned dependencies passes all 62
  tests and contains neither Flask nor Waitress.
- The real-model ASGI smoke test passes OTP login through a fake local sender,
  explicit model load, strict JSON chat, unload, reload, and process cleanup
  when the app shuts down. It uses temporary auth state and an unused model
  port; it sends no email and leaves production model state untouched.

The HTTP test adapter selects WSGI or ASGI transport, allowing the same assertions
to cover both implementations. The real-server regression verifies that status
requests remain responsive while an inference request waits.

## Commands

```sh
.venv/bin/python -m pip install -r requirements-test.lock
make test
make asgi-runtime-test
```

`requirements.lock` pins runtime packages; `requirements-test.lock` includes
those pins and the HTTP test dependencies. A different verification environment
can be selected with `make test PYTHON=/path/to/venv/bin/python`.

These checks do not establish a memory or throughput improvement over the
previous server. CPU inference uses the same runtime and model configuration.
The production checkout is updated only by a requested `make local` deployment
from `/root/repos/edge.ai.msheriff.com`.
