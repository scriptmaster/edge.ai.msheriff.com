"""Explicit opt-in smoke test using the installed model, never public credentials."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from model import ModelController

root = Path(__file__).resolve().parents[1]
model = ModelController(
    root / ".runtime/llama-server",
    root / ".runtime/SmolLM2-135M-Instruct-Q8_0.gguf",
)
try:
    print(json.dumps({"before": model.status()}), flush=True)
    for iteration in range(2):
        start = time.monotonic()
        model.load()
        deadline = time.monotonic() + 60
        while model.status()["state"] == "loading" and time.monotonic() < deadline:
            time.sleep(0.2)
        assert model.status()["state"] == "loaded", model.status()
        print(json.dumps({"cycle": iteration, "load_seconds": time.monotonic()-start,
                          "loaded": model.status()}), flush=True)
        prompt = ["What is the capital of France?", "Explain what RAM does in two short paragraphs."][iteration]
        start = time.monotonic()
        document = model.reply([{"role": "user", "content": prompt}])
        print(json.dumps({"cycle": iteration, "reply_seconds": time.monotonic()-start,
                          "document": document, "after_reply": model.status()}), flush=True)
        process = model.process
        unloaded = model.unload()
        assert process.poll() is not None
        assert unloaded["state"] == "unloaded" and unloaded["model_bytes"] == 0
        print(json.dumps({"cycle": iteration, "unloaded": unloaded}), flush=True)
finally:
    model.unload()
