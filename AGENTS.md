# Edge AI development

- The development repository is `/root/repos/edge.ai.msheriff.com`.
- Make source changes, run tests, and perform Git operations here.
- The deployed application is `/var/www/edge.ai.msheriff.com`; do not edit it
  directly. Application data and model files remain in `/var/lib/edge-ai`.
- The web application uses FastAPI and one Uvicorn worker. Keep blocking
  provider, SQLite, and inference operations off the event loop.
- Install the pinned development dependencies with
  `.venv/bin/python -m pip install -r requirements-test.lock`.
- Run `make test` for the unit and JavaScript checks. `make runtime-test`
  explicitly starts a model on port 5515; check that port is available first.
  `make asgi-runtime-test` tests real-model HTTP behavior on an isolated port.
- `make memory-runtime-test` exercises the configured local SurrealDB and
  private HTTP APIs with a unique fixture, then deletes only that fixture.
- Saved facts use the standard SurrealDB SDK and a database-scoped account.
  Keep memory APIs administrator-only; public chat must not save or recall facts
  automatically.
- When deployment is requested, run `make local` as root from this repository.
- Keep credentials only in `/var/www/keys/.env`, with directory mode `0700`
  and file mode `0600`. Never print or commit secret values.
- Keep virtual environments, downloaded models, runtime binaries, databases,
  and local configuration out of Git; retain the existing ignore rules.
- Maintain three to five actionable next steps in `docs/next.md`, duplicated
  verbatim under `## Next steps` in `README.md`.
