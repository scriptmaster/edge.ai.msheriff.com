# edge.ai.msheriff.com

A lightweight Python chatbot using FastAPI, Uvicorn, a dedicated CPU llama.cpp
process, and vendored EmeraldCSS from css.msheriff.com. No frontend build step,
Node runtime, PyTorch, Redis, or external inference API is required.

Development source lives at `/root/repos/edge.ai.msheriff.com`.
The deployed application lives at `/var/www/edge.ai.msheriff.com`.
Application state and the model live at `/var/lib/edge-ai`.

## Model and replies

The requested [EdgeCoder-31M](https://huggingface.co/knowledgator/EdgeCoder-31M)
is an encoder without a generation head. Following explicit approval, chat
uses [SmolLM2-135M-Instruct](https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct)
in Q8_0 GGUF format (144,811,360 bytes), on CPU with two threads and a
2,048-token context. Small model quality is limited; check important answers.

Pinned quantization: `bartowski/SmolLM2-135M-Instruct-GGUF`, revision
`09816acd5d99df7be770d85ea30822623dab342c`, file
`SmolLM2-135M-Instruct-Q8_0.gguf`, SHA-256
`5a1395716f7913741cc51d98581b9b1228d80987a9f7d3664106742eb06bba83`.
Both model repositories declare Apache-2.0. The llama.cpp runtime is copied
from the host installation into its own runtime directory so its directory
scan cannot encounter inaccessible, unrelated executables.

`POST /api/chat` returns exactly a JSON object with `paragraphs`, an array of
one to two nonempty strings of at most 450 characters each. A system prompt
requests short answers, llama.cpp constrains JSON generation with a schema,
and Python validates the result. Incomplete or invalid output returns `502`;
the application does not invent an answer. Requests contain up to three prior
turns and the current user message, with server-side size and role validation.
No public request implicitly loads the model.

The browser displays the paragraphs and an expandable JSON document. It holds
conversation context in memory for the current page only. Reloading the page
starts a fresh conversation. Chat content is not saved in the auth database
or application logs. Native inference logs are discarded.

## Authentication and model lifecycle

Only `msheriffusa@gmail.com` can become an administrator. SenderMesh sends an
OTP through `POST https://sendermesh.com/api/send`; status `200` means accepted
for delivery, rather than proof of inbox delivery. There is no password or
public registration. OTPs expire in ten minutes, allow five guesses, are bound
to an HttpOnly challenge cookie, and are consumed once. Rate limits persist in
SQLite, including one email request per minute, five per hour, and ten per day.

Sessions expire after eight hours, persist across application restarts, and
are revoked on logout. OTP and session digests use `EDGE_AUTH_SECRET`, stored
only in `/var/www/keys/.env`. Cookies use `Secure`, `HttpOnly`, host-only scope,
and `SameSite=Strict`. Mutations require the exact same Origin; authenticated
mutations also require the session's CSRF token. No OTPs or session credentials
are logged or returned in API bodies.

- `GET /api/status`: current model state and app/model/total RSS bytes.
- `GET /api/auth/session`: administrator status and CSRF token for a valid session.
- `POST /api/auth/request-code`: request a code for the fixed administrator email.
- `POST /api/auth/verify`: consume the challenge cookie and submitted six-digit code.
- `POST /api/auth/logout`: revoke the session; model state stays as it is.
- `POST /api/model/load`: start the dedicated model process, administrator only.
- `POST /api/model/unload`: stop that process, administrator only, releasing its RSS.
- `GET /healthz`: web application health, independent of model loading.

The service starts unloaded and never loads a model from chat/status requests
or after a restart. Loading/unloading transitions are visible. Only one
inference request runs at a time; another receives `429`. Unloading during
inference terminates the process and the pending reply fails safely. The next
administrator load starts a new process. Auth/session/rate-limit operations
are transactional and do not alter model state.

## Auth choice

For one administrator, SenderMesh email OTP plus opaque server sessions is the
smallest fit for the requested flow. Keycloak introduces a separate managed
service, database, and memory overhead. Okta is a reasonable managed OIDC choice
if several apps need centralized identity and its commercial terms fit. Keycloak has subsequently been installed as requested; connecting it to the chatbot remains a separate configuration step.

References: [Keycloak sizing](https://www.keycloak.org/high-availability/single-cluster/concepts-memory-and-cpu-sizing),
[Okta email authenticator](https://help.okta.com/oie/en-us/content/topics/identity-engine/authenticators/configure-email-authenticator.htm).

## Run and deploy

Create a project `.venv` and install the pinned development environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.lock
```

`requirements.lock` pins runtime dependencies; `requirements-test.lock` adds
the HTTP test client. Save the model and
an executable copy of `llama-server` under `.runtime/` (both ignored). Run
`make test` for unit/security and HTTP regression checks. Use
`make asgi-runtime-test` for real-model HTTP authentication, load, chat,
unload, and shutdown checks with isolated state and an unused model port.
The original `make runtime-test` is also retained; it requires port 5515 to
be available.
All code changes, builds, and tests run in the development checkout.
Optional browser QA uses `tests/preview_server.py` (a localhost-only fake OTP
sender) and `tests/browser-qa.cjs`. Install Playwright and its Chromium browser
in a temporary location and set `PLAYWRIGHT_MODULE` to its `playwright-core`
module before running the browser script. The browser tooling used for this
release was removed after QA as part of the requested disk cleanup; it is not
an application runtime dependency.

From `/root/repos`, deploy only this independent project with:

```sh
make -C edge.ai.msheriff.com local
```

The installer verifies tests and the model checksum, preserves an existing
release in `/var/backups`, copies the app and its environment, creates the
unprivileged `edge-ai` account, adds a missing `EDGE_AUTH_SECRET` to the central
secrets file with a restricted backup, and installs `edge-ai.service`. It adds
only the new domain's Nginx site and provisions TLS with HTTP-01. Existing
GoaCMS production files, services, and proxy routes are preserved.

The web app listens on `127.0.0.1:5514`. Only its dedicated inference process
uses `127.0.0.1:5515`. Nginx proxies HTTPS to `5514`; HTTP preserves the route
and query string while redirecting to HTTPS. The service is limited to 3500 MiB
and two CPU cores. Uvicorn runs native ASGI in one process. Blocking database, email,
provider and inference work runs in worker threads, keeping the event loop
available for other requests. Lifespan shutdown unloads the model. Do not
run multiple web workers because each would otherwise own separate model state.
The memory display reports current resident memory, not a historical peak;
filesystem cache and operating-system memory are not included.

`SENDERMESH_API_KEY` is preferred; the existing `SENDERMESH_SUPER_ADMIN_TOKEN`
is used when a separate API key is absent. `SENDERMESH_FROM_EMAIL` defaults to
`noreply@sendermesh.com`. Secret values remain in the central protected file.
The model subprocess receives a small explicit environment without credentials.

## Original deployment verification

Deployed over HTTPS with a dedicated certificate. The live home page, static
assets, `/healthz`, and `/api/status` return `200`. Anonymous
`POST /api/model/load` and `POST /api/model/unload` return `401`; a foreign
Origin is rejected with `403`. A real OTP request was accepted by SenderMesh
with `200`. Actual inbox receipt and the user's browser sign-in remain to be
confirmed. No test OTP or credentials are recorded here.

All 42 unit/security tests and local desktop/mobile browser checks passed,
including OTP verification, loading, strict JSON chat, unloading, sign-out,
and zero horizontal overflow. Real CPU tests measured about 32 MB web-app RSS
when unloaded and about 258–265 MB app+model RSS after a reply. Model RSS goes
to zero after unloading; the production service is left unloaded.

The full-root cleanup increased available space from approximately 53 MB to
about 22 GiB. The [cleanup audit](docs/disk-cleanup.json) records exact-path
removals and preserved dependencies. Existing GoaCMS remains available.

## Model selection and privacy update

Public pages and status identify models only as Model A or Model B. Model A
is the originally requested knowledgator/EdgeCoder-31M checkpoint. Model B is
the existing chat model. Email input is empty and editable; the authorized
email remains enforced on the server. Actual model names and the administrator
email are absent from public HTML/static JavaScript and anonymous status.
`POST /api/model/select` requires an admin session, CSRF token and same Origin.
Unload before switching. Selection defaults to B after a service restart.

Model A uses a separate CPU encoder process and returns a JSON encoding with
384 pooled features and an explanatory paragraph; it does not generate prose.
Its resident memory measured about 556 MiB, dropping to zero on unload. The
web service memory limit is now 3500 MiB for the full catalog. The `.encoder-venv`
uses CPU PyTorch; `requirements-encoder.lock` records tested packages. Its
production libraries share hardlinks with the immutable development environment
to avoid duplicate disk allocation. Model files live in `/var/lib/edge-ai/encoder`.

The actual README FlashDeBERTa test used flashdeberta 0.0.9. CUDA inference
failed because this host has no GPU/CUDA runtime; a CPU FlashDeBERTa attempt
also failed. The README's standard Transformers CPU path passed with output
shape `[1, 7, 384]`. No Flash acceleration is claimed or silently substituted.

## Keycloak container service

Keycloak 26.8.2 is installed as `keycloak.service`, managed by systemd through
a standalone nerdctl 2.4.2 client and existing containerd. Podman installation
was not possible due to existing APT dependency conflicts; unrelated packages
and the existing containerd service were not changed. The container runs
production mode with its own PostgreSQL database/user on the existing server.
It binds only `127.0.0.1:5520`, behind HTTPS Nginx at
`https://auth.ai.msheriff.com`. TLS renewal uses the existing Nginx reload hook.
The container memory limit is 1280 MiB and its Java heap limit is 640 MiB.

Bootstrap username is `admin`. The password is stored only as
`KC_BOOTSTRAP_ADMIN_PASSWORD` in `/var/www/keys/.env`; database credentials
use `KC_DB_PASSWORD` in the same protected file. No credential values are
included in source or chat. The temporary bootstrap account must be replaced
after first administrative login. Keycloak installation does not migrate or
change the chatbot's existing SenderMesh OTP authentication.

Installer/source: `deploy/install-keycloak.py`, `deploy/keycloak.service`,
and `deploy/auth.ai.msheriff.com.conf`. The public master-realm OIDC discovery
endpoint and HTTPS issuer have been verified after a service restart.

## RAM and administrator details

The RAM total is current app/model resident memory. The `(Free: N%)` label
below it is server `MemAvailable / MemTotal` from `/proc/meminfo`, including
reclaimable cache. It updates with status polling: green at 25% and above,
yellow from 5% to below 25%, red below 5%. Disconnected status shows an unknown
percentage rather than stale free memory.

Actual model names are delivered only by authenticated `GET /api/model/catalog`
and displayed inside the admin popup. Public HTML, JavaScript, and status keep
A/B names. Signing out clears the private model labels. Model A's actual JSON
encoding result opens automatically in the conversation. No chat-generation
head has been added or substituted for the original encoder checkpoint.

## Simplified chat controls

The repeated offline messages and JSON replies badge are removed. The input
placeholder is always "Write a question". The sidebar model label opens the
model controls for signed-in administrators and is disabled and grey for
other users. Model loading permissions and the single header status remain
unchanged.

The top chat-toolbar model label has been removed. Approved reductions 1, 2,
and 3 are applied: welcome marketing/subtitle copy and repeated sidebar session
copy are removed; signed-in desktop administrators use the model label rather
than a second controls shortcut. Guest sign-in and mobile controls remain.
The popup keeps actual names in the selector, one status and load/unload
buttons, without a repeated model heading or permission/unload explanations.

## A–E catalog and verified comparisons

A remains the original EdgeCoder checkpoint and B remains the original SmolLM2
chat model. Neither has been replaced. B remains the selection after a restart;
no model loads automatically. C, D and E are additional choices available to
administrators. Public pages and anonymous status retain only letter labels.

| Label | Model | Purpose | Measured model RSS after inference |
| --- | --- | --- | --- |
| A | knowledgator/EdgeCoder-31M | Original encoder, 384 pooled features | about 615 MB |
| B | HuggingFaceTB/SmolLM2-135M-Instruct | Existing chat baseline | about 250 MB |
| C | microsoft/deberta-base | Fill `[MASK]` with predicted words | about 1040 MB |
| D | LiquidAI/LFM2.5-1.2B-Instruct, Q4_K_M | Dense chat model | about 1320 MB |
| E | LiquidAI/LFM2-8B-A1B, IQ2_M | MoE trial, low-bit quantization | about 2776 MB |

D and E returned all five tested capitals correctly: Paris, Berlin, Tokyo,
Brasília and Bogotá. D took approximately 1.8–2.2 seconds per tested factual
question; E took 9–12 seconds. These are short-prompt CPU samples, not a general
quality guarantee. Low-bit E was chosen because the larger official MoE files
would not fit this host's available RAM safely. D is the smaller/faster option
in this comparison; the default has not been changed. B answered two of the
five capital questions correctly and remains available as the original baseline.

C returned Paris for `The capital of France is [MASK].` and cold for
`The opposite of hot is [MASK].`. A still returns its actual encoder output.
Every tested model's process RSS returned to zero after explicit unloading.
Trial documents are in `docs/model-a-test.json`, `docs/model-b-test.json`, `docs/model-c-test.json`,
`docs/model-d-test.json`, and `docs/model-e-test.json`.

D/E use a separate static CPU llama.cpp runtime built from upstream tag
`v1.1.0`. B keeps its existing runtime. Checkpoint revisions, file sizes and
SHA-256 checksums are pinned in `models.lock.json`; the runtime archive and
executable digests are recorded in `runtime.lock.json`. Deployment hardlinks the
immutable D/E model files to avoid duplicate storage. C's saved checkpoint is
under `.deberta-model/` and is deployed to `/var/lib/edge-ai/deberta-base`.
A's original cache under `/var/lib/edge-ai/encoder` remains intact.

C was loaded with `AutoModelForMaskedLM(..., legacy=False)` so the original
`lm_predictions` weights are used rather than newly initialized legacy-head
weights. Its tokenizer saves `[MASK]` with `lstrip=True`; otherwise an extra
space token changed predictions in the tested library version. No prediction
head was trained or randomly initialized for the deployed C checkpoint.

## Short-answer response format

The system prompt asks for a short answer first and a complete explanatory
sentence second. The server normalizes short replies to that form and retains
Unicode accents in JSON. For example:

```json
{"paragraphs":["3","For your question “What is 1+2?”, the answer is 3."]}
```

Bounded, explicitly written binary arithmetic uses Decimal operations on the
server, rather than trusting a tiny model to calculate it. No `eval` or code
execution is used. Verified cases include 1+2, 2+2, 12-5, 7*8 and 20/4; tests also
cover negatives, decimals, Unicode operators and division by zero. These
arithmetic checks are identified separately from model answers in the trial
JSON. Capital answer formatting extracts only the capital asserted by the
model; it does not look up or invent country facts. B's factual answers remain
less reliable than the tested D/E answers despite consistent formatting.

## Administrator Hugging Face model search

The popup includes a collapsed Hugging Face search section. It searches public
GGUF repositories, lists eligible single-file GGUF artifacts up to 3 GB, and
starts an explicit background download. Projector, calibration and split-file
artifacts are excluded. Files are pinned to the repository revision and checked
against the published SHA-256, exact size and GGUF magic before registration.
Downloaded entries receive F through Z labels in a persistent private registry.
Retrying the same installed artifact reuses its entry. Downloading never
switches or loads a model. An admin must unload, select, then load explicitly.
The runtime must support the selected architecture; GGUF alone does not ensure
compatibility. Python remote model code is never downloaded or executed.

- `GET /api/models/search?q=LiquidAI`: admin-only repository search.
- `GET /api/models/files?repo=LiquidAI%2FLFM2.5-1.2B-Instruct-GGUF`: admin-only file metadata.
- `POST /api/models/download`: admin-only, same-Origin and CSRF-protected download start.
- `GET /api/models/download`: private job progress, resumed when reopening the popup.

Search results and actual model identities are cleared on sign-out, including
responses arriving after logout. The unprivileged service uses the protected
`/var/lib/edge-ai` state directory. Only one model is active at a time. GGUF
loads check available RAM; the service has a 3500 MiB ceiling and two-core CPU
quota. Downloads and registered artifacts persist across browser reloads.

For further comparisons, relevant candidates are
[SmolLM2-360M-Instruct](https://huggingface.co/HuggingFaceTB/SmolLM2-360M-Instruct),
[SmolLM2-1.7B-Instruct](https://huggingface.co/HuggingFaceTB/SmolLM2-1.7B-Instruct),
[SmolLM3-3B](https://huggingface.co/HuggingFaceTB/SmolLM3-3B), and
[DeBERTa-v3-xsmall-SQuAD2](https://huggingface.co/nlpconnect/deberta-v3-xsmall-squad2).
The last extracts answers from supplied context and would require a separate QA
adapter; these candidates were researched, not installed. The current search
loader supports GGUF chat files, not arbitrary Transformers task checkpoints.

Primary references:
[Liquid dense model](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF),
[Liquid MoE model](https://huggingface.co/LiquidAI/LFM2-8B-A1B),
[MoE quantization](https://huggingface.co/bartowski/LiquidAI_LFM2-8B-A1B-GGUF),
[DeBERTa base](https://huggingface.co/microsoft/deberta-base).


The final release also passed desktop/mobile browser checks, including private
A–E names, blank email input, search/file selection, no automatic model loading,
and clearing private results at logout. A real 144,811,360-byte HF download was
checksum-verified as the service user in an isolated registry; the live catalog
was not modified by that test. The model runtime, original weights and new model
checkpoints were retained; temporary browser/build tools were removed afterward.

## Model speed reporting

Administrators see the average response time beside each model in the dropdown.
The popup's **Model speed table** link opens `/admin/model-speeds` in a new window.
This route requires an administrator session and shows actual model names,
request latency, fastest/slowest requests, total samples and live samples.
The page refreshes every 10 seconds while visible. Public visitors receive 401.

Initial CPU measurements from the saved integration trials (2026-11-29):

| Model | Average | Fastest | Slowest | Samples |
| --- | ---: | ---: | ---: | ---: |
| A — EdgeCoder-31M | 0.19 s | 0.19 s | 0.19 s | 1 |
| B — SmolLM2-135M-Instruct | 1.00 s | 0.51 s | 1.83 s | 5 |
| C — DeBERTa-base | 0.66 s | 0.13 s | 1.19 s | 2 |
| D — LFM2.5-1.2B-Instruct | 1.90 s | 1.77 s | 2.20 s | 5 |
| E — LFM2-8B-A1B | 10.36 s | 9.06 s | 11.99 s | 5 |

These are small samples of different tasks: A encodes, C predicts masked words,
and B/D/E generate text. Prompt and output lengths differ; this is not a
controlled ranking. No tokens-per-second measurements are claimed. Loading,
failed requests, and server-calculated arithmetic or clock replies are excluded.

`model-speeds.json` seeds the existing trials. Successful live inference adds
only aggregate counts and durations to `/var/lib/edge-ai/model-speeds.sqlite`,
which persists across restarts; prompts and outputs are never stored there.
Newly downloaded models display **Not measured** until their first successful
inference. Viewing the report never loads a model or creates the statistics DB.

## FastAPI migration verification

The migration was tested before deployment: all 59 shared behavioral tests
passed on Flask/Waitress first, then passed unchanged on FastAPI/Uvicorn.
Three additional ASGI checks cover lifecycle cleanup, streamed body limits,
and trusted proxy client addresses. The JavaScript checks and real-model
ASGI smoke test also pass. A clean environment contains no Flask or Waitress.
See [migration details](docs/fastapi-migration.md).

## Server and SurrealDB RAM

The existing RAM popover includes server used/total RAM, available server RAM,
Python app RSS, local SurrealDB RSS, model RSS and model file size. Process
figures use MiB; server used/total uses GiB. Server used
excludes buffer/cache, matching the host's `free` accounting. The existing free
percentage remains `MemAvailable / MemTotal`; the main RAM number still reports
Python plus model RSS. These process readings are parts of server usage and
must not be added to the server total. SurrealDB is a shared service.

`GET /api/status` adds `system_used_bytes`, `surrealdb_bytes`, and
`surrealdb_state`. Local SurrealDB RSS comes from readable `/proc` process
status files. Unknown measurements are null and display an em dash; a stopped
service reports zero with a stopped label. Disconnected readings are cleared.
No container socket access or elevated application privileges are needed.

## Local saved facts

Administrator controls include **Saved facts**, with **Remember** and **Recall**
actions. Remember explicitly saves a fact; Recall searches by name or keyword.
The normal chat flow does not automatically save or recall facts. Public
visitors cannot access saved facts; results and inputs clear at sign-out or
when a memory request rejects an expired session, including responses arriving
after sign-out.

The standard `surrealdb==3.0.0` SDK connects to the existing local SurrealDB 4.0.2
server. Facts live in the dedicated `edge_ai` namespace and `memory` database,
using a database-scoped account. The existing disk-backed database container
and its other databases are preserved. No separate Agent Memory service or
embedding model is started. Recall uses keyword overlap, not semantic inference
or automatic entity extraction.

- `POST /api/memory/remember` saves a fact, returns `201`, and requires the admin
  session, exact Origin and CSRF token. Body: `{"text":"Alice was promoted to CTO."}`.
- `GET /api/memory/recall?q=Alice` returns up to ten matching facts to the signed-in
  administrator, with `no-store` caching.

Facts are limited to 2,000 characters and queries to 500. Repeating the same
trimmed fact updates its existing record. User text is bound as query parameters.
Database failures return a generic `503` while normal chat and model controls
remain independent. The SDK is loaded only when memory is used.

Protected settings in `/var/www/keys/.env` are `EDGE_SURREALDB_URL`,
`EDGE_SURREALDB_NAMESPACE`, `EDGE_SURREALDB_DATABASE`, `EDGE_SURREALDB_USERNAME`,
and `EDGE_SURREALDB_PASSWORD`. Credentials are not included in the repository.
The fact schema is in `deploy/memory-schema.surql`.

`make memory-runtime-test` tests the real SDK and private APIs with an isolated
auth database, fake OTP sender and one unique fact, then removes only that fact.
It uses process settings, or the protected central file when readable. All 76
unit/security/metrics tests and JavaScript checks pass; desktop/mobile browser
checks cover RAM, saved facts, logout privacy and layout.

The vendor's `surrealdb.memory.Memory` example targets its separate Agent Memory
service. This app uses the approved standard local database SDK instead.

References: [Python memory client](https://github.com/surrealdb/surrealdb.py/tree/main/memory),
[Agent Memory deployment options](https://surrealdb.com/agent-memory).

## Changing models and saved facts

Local saved facts use keyword recall; no embedding or extraction model runs in
SurrealDB. Switching the chat LLM leaves the facts in the same database.
Administrators can unload the active model, choose another compatible model in
the catalog, and load it without restarting the app. Only one is loaded at a
time. A and C are encoding and masked-word models, not chat LLMs.

For future semantic recall, SurrealDB can store vectors generated by a chosen
local model or API. Track the embedding model and vector dimensions with each
collection; a different embedding model requires re-embedding the original
facts and rebuilding its vector index. Changing only the chat LLM does not.

References: [embedding pipelines](https://surrealdb.com/docs/learn/data-models/vector-search/embedding-pipelines),
[embedding model changes](https://surrealdb.com/learn/ai/vector-embeddings).

## Current-time questions

Questions such as "What is the time right now?" return a fresh date/time from
the server's UTC clock, including the UTC label, in the existing `paragraphs`
JSON format. This applies to chat models, including D. A model must still be
loaded; busy and unloaded responses retain their existing behavior. Encoder A
and masked-word model C keep their original tasks.

Each recognized request to `POST /api/chat` calls the local
`get_current_time()` function again, including repeated questions in the same
conversation. It returns a structured UTC timestamp with `source: server_clock`;
the existing chat response stays in the `paragraphs` format. Common polite
requests such as "Can you tell me the time?" use the same function. No clock
answer is cached, stored in SurrealDB, or supplied by model inference.
Clock replies do not add model-speed samples. Questions about time complexity, the nature of time,
or other topics continue through normal model inference.

## Next steps

- Sign into Keycloak as admin using KC_BOOTSTRAP_ADMIN_PASSWORD from the protected central secrets file and replace the temporary bootstrap account.
- Define the Keycloak realm/client and intended OTP or SSO flow before connecting chatbot authentication to Keycloak.
- Add administrator-only correction and deletion of saved facts while keeping public chat isolated from private memory.
- Compare D and E on real prompts before approving a new default; keep A and B available for comparison.
- Test an administrator Hugging Face download and confirm compatibility and available RAM before loading; measure latency and peak memory with the longest expected prompts before increasing context length or concurrency.
