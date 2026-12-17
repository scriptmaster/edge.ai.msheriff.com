.PHONY: test runtime-test local

test:
	.venv/bin/python -m unittest discover -s tests -v
	node --check static/chat.js
	node --check static/model-speeds.js
	node tests/memory-ui.cjs

runtime-test:
	.venv/bin/python tests/integration_runtime.py

local:
	./deploy/install.sh
