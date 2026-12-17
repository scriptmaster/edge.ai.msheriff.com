.PHONY: test runtime-test asgi-runtime-test local

PYTHON ?= .venv/bin/python

test:
	$(PYTHON) -m unittest discover -s tests -v
	node --check static/chat.js
	node --check static/model-speeds.js
	node tests/memory-ui.cjs

runtime-test:
	$(PYTHON) tests/integration_runtime.py

asgi-runtime-test:
	$(PYTHON) tests/integration_asgi.py

local:
	./deploy/install.sh
