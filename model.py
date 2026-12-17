"""One explicitly loaded CPU process. Stopping it releases the model's RSS."""
import json
import re
from decimal import Decimal
from datetime import datetime, timezone
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

MODEL_NAME = "SmolLM2-135M-Instruct"
SCHEMA = {
    "type": "object",
    "properties": {
        "paragraphs": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": 450},
            "minItems": 1,
            "maxItems": 2,
        },
    },
    "required": ["paragraphs"],
    "additionalProperties": False,
}
SYSTEM_PROMPT = (
    'Return only JSON with a "paragraphs" array. Answer the current question. '
    'For a short factual or arithmetic answer, the first entry is only the '
    'answer: a number, word, or short name. The second entry is a complete '
    'sentence explaining that answer. Do not repeat fragments. '
    'For longer explanations use one or two concise paragraphs. '
    'Keep names and accents correctly spelled.'
)


class ModelError(Exception):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


def system_memory(path="/proc/meminfo"):
    values = {}
    for line in Path(path).read_text().splitlines():
        key, value = line.split(":", 1)
        if key in {"MemTotal", "MemAvailable", "MemFree",
                   "Buffers", "Cached", "SReclaimable"}:
            values[key] = int(value.split()[0]) * 1024
    total = values["MemTotal"]
    available = values["MemAvailable"]
    cache = sum(values.get(key, 0) for key in ["Buffers", "Cached", "SReclaimable"])
    used = total - values.get("MemFree", available) - cache
    return {
        "system_used_bytes": max(0, min(total, used)),
        "system_total_bytes": total,
        "system_available_bytes": available,
        "system_free_percent": available * 100 / total,
    }


def rss_bytes(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return 0


def validate_document(document):
    if not isinstance(document, dict) or set(document) != {"paragraphs"}:
        raise ModelError("The model did not produce the required JSON document.", 502)
    paragraphs = document["paragraphs"]
    if not isinstance(paragraphs, list) or not 1 <= len(paragraphs) <= 2:
        raise ModelError("The model did not produce short paragraphs.", 502)
    if any(
        not isinstance(item, str) or not item.strip() or len(item) > 450
        for item in paragraphs
    ):
        raise ModelError("The model did not produce short paragraphs.", 502)
    return {"paragraphs": [item.strip() for item in paragraphs]}


CURRENT_TIME_QUESTION = re.compile(
    r"(?:please )?(?:(?:can|could|would) you )?"
    r"(?:what time is it|"
    r"what(?: is|'s) (?:the (?:current )?|current )time|"
    r"tell me (?:(?:the )?(?:current )?time|what time it is)|"
    r"(?:the )?current time|time)"
    r"(?: (?:right now|now|currently|in utc|utc|in gmt|gmt|please))*"
)


def is_current_time_question(question):
    if not isinstance(question, str):
        return False
    text = " ".join(question.casefold().replace("’", "'").split())
    text = re.sub(r",\s*please(?=[ ?.!]*$)", " please", text)
    return bool(CURRENT_TIME_QUESTION.fullmatch(text.rstrip(" ?.!")))


def get_current_time(now=None):
    """Read the live clock per call; never infer or cache a time answer."""
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {
        "timestamp": current.isoformat(timespec="seconds"),
        "timezone": "UTC",
        "source": "server_clock",
    }


def current_time_document(question, now=None):
    if not is_current_time_question(question):
        return None
    result = get_current_time(now=now)
    return {
        "paragraphs": [
            result["timestamp"].replace("T", " ").replace("+00:00", " UTC"),
            "This is the current time from the server clock in UTC.",
        ],
    }


def arithmetic_answer(question):
    match = re.fullmatch(
        r"\s*(?:(?:what is|calculate|compute|evaluate)\s+)?"
        r"(-?\d{1,8}(?:\.\d{1,8})?)\s*([+*/×÷−-])\s*"
        r"(-?\d{1,8}(?:\.\d{1,8})?)\s*[?=]?\s*",
        question, re.IGNORECASE,
    )
    if not match:
        return None
    left, operator, right = match.groups()
    left, right = Decimal(left), Decimal(right)
    if operator in {"/", "÷"} and right == 0:
        raise ModelError("Division by zero is undefined.", 400)
    if operator == "+":
        result = left + right
    elif operator in {"-", "−"}:
        result = left - right
    elif operator in {"*", "×"}:
        result = left * right
    else:
        result = left / right
    text = format(result, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def short_answer_document(answer, question):
    answer = answer.strip()
    # Keep the explanatory sentence within the same 450-character API limit.
    question = " ".join(question.split())
    budget = 450 - len(answer) - len('For your question “”, the answer is .')
    if len(question) > budget:
        question = question[:budget - 1].rstrip() + "…"
    ending = "" if answer.endswith((".", "!", "?", "。", "！", "？")) else "."
    return {"paragraphs": [
        answer,
        f'For your question “{question}”, the answer is {answer}{ending}',
    ]}


def format_reply(document, question):
    document = validate_document(document)
    answer = document["paragraphs"][0]
    # Extract the short answer from a complete assertion supplied by the model;
    # this changes presentation, never the asserted capital or its spelling.
    if re.search(r"\bcapital\b", question, re.IGNORECASE):
        match = re.fullmatch(
            r"(?:The\s+)?capital(?:\s+city)?\s+of\s+.+?\s+is\s+(.+?)[.!?]?",
            answer, re.IGNORECASE,
        )
        if match:
            short = re.split(r"[.!?]\s+|,\s+(?=[a-z])", match.group(1), maxsplit=1)[0]
            short = short.strip().rstrip(".!?")
            return short_answer_document(short, question)
    if len(answer) <= 120 and len(answer.split()) <= 12:
        return short_answer_document(answer, question)
    return document


class ModelController:
    def __init__(self, binary, model_path, port=5515):
        self.binary = Path(binary)
        self.model_path = Path(model_path)
        self.port = port
        self.process = None
        self.state = "unloaded"
        self.last_error = None
        self.lock = threading.RLock()
        self.generation = threading.Lock()
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, route, payload=None, timeout=3):
        body = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{route}", data=body,
            headers={"Content-Type": "application/json"},
        )
        with self.http.open(request, timeout=timeout) as response:
            return json.load(response)

    def status(self):
        with self.lock:
            if self.process and self.process.poll() is not None:
                self.process = None
                if self.state != "unloaded":
                    self.state = "error"
                    self.last_error = "The model process stopped. An admin can reload it."
            model_rss = rss_bytes(self.process.pid) if self.process else 0
            app_rss = rss_bytes(os.getpid())
            return {
                **system_memory(),
                "model": MODEL_NAME,
                "state": self.state,
                "error": self.last_error,
                "app_bytes": app_rss,
                "model_bytes": model_rss,
                "total_bytes": app_rss + model_rss,
                "model_file_bytes": (
                    self.model_path.stat().st_size if self.model_path.is_file() else 0
                ),
                "memory_kind": "Current resident memory (RSS)",
                "busy": self.generation.locked(),
            }

    def command(self):
        return [str(self.binary), "--model", str(self.model_path),
                     "--host", "127.0.0.1", "--port", str(self.port),
                     "--ctx-size", "2048", "--threads", "2",
                     "--threads-batch", "2", "--parallel", "1",
                     "--n-gpu-layers", "0", "--no-webui",
                     "--batch-size", "128", "--ubatch-size", "128"]

    def runtime_ready(self):
        return self.binary.is_file() and self.model_path.is_file()

    def load(self):
        with self.lock:
            self.status()
            if self.state in {"loaded", "loading"}:
                return self.status()
            if self.state == "unloading":
                raise ModelError("The model is still unloading.", 409)
            if not self.runtime_ready():
                raise ModelError("The model runtime or model file is not installed.")
            # Only required non-secret variables reach the inference process.
            child_env = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(self.model_path.parent),
                "LANG": "C.UTF-8",
                "OMP_NUM_THREADS": "2",
                "EDGE_MODEL_PORT": str(self.port),
                "EDGE_ENCODER_PATH": os.environ.get("EDGE_ENCODER_PATH", "/var/lib/edge-ai/deberta-base"),
            }
            try:
                self.process = subprocess.Popen(
                    self.command(),
                    cwd=self.binary.parent, env=child_env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True,
                )
            except OSError:
                self.state = "error"
                self.last_error = "The model process could not start."
                raise ModelError(self.last_error) from None
            self.state = "loading"
            self.last_error = None
            thread = threading.Thread(
                target=self.wait_ready, args=(self.process,), daemon=True,
            )
            thread.start()
            return self.status()

    def wait_ready(self, process):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            with self.lock:
                if self.process is not process or self.state != "loading":
                    return
                if process.poll() is not None:
                    self.status()
                    return
            try:
                ready = self.request("/health")
                if ready.get("status") == "ok":
                    with self.lock:
                        if self.process is process and self.state == "loading":
                            self.state = "loaded"
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.5)
        with self.lock:
            if self.process is process and self.state == "loading":
                self.stop_process(process)
                self.process = None
                self.state = "error"
                self.last_error = "The model did not become ready. An admin can retry."

    @staticmethod
    def stop_process(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def unload(self):
        with self.lock:
            if self.state == "unloading":
                return self.status()
            process = self.process
            self.state = "unloading"
        if process:
            self.stop_process(process)
        with self.lock:
            self.process = None
            self.state = "unloaded"
            self.last_error = None
            return self.status()

    def templated_reply(self, messages):
        if not self.generation.acquire(blocking=False):
            raise ModelError("The model is busy. Try shortly.", 429)
        try:
            with self.lock:
                if self.status()["state"] != "loaded":
                    raise ModelError("An admin must load the model first.")
                process = self.process
            calculated = arithmetic_answer(messages[-1]["content"])
            if calculated is not None:
                return short_answer_document(calculated, messages[-1]["content"])
            clock_document = current_time_document(messages[-1]["content"])
            if clock_document is not None:
                return clock_document
            try:
                result = self.request("/v1/chat/completions", {
                    "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + messages,
                    "max_tokens": 384,
                    "temperature": 0.0,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "response_format": {"type": "json_object", "schema": SCHEMA},
                }, timeout=60)
                document = json.loads(result["choices"][0]["message"]["content"])
            except (OSError, ValueError, KeyError, TypeError):
                raise ModelError("The model could not complete a JSON reply.", 502) from None
            with self.lock:
                if self.process is not process or self.state != "loaded":
                    raise ModelError("The model was unloaded before completion.")
            return format_reply(document, messages[-1]["content"])
        finally:
            self.generation.release()

    def reply(self, messages):
        # Requests never start or implicitly reload the model.
        if not self.generation.acquire(blocking=False):
            raise ModelError("The model is answering another message. Try shortly.", 429)
        try:
            with self.lock:
                if self.status()["state"] != "loaded":
                    raise ModelError("The model is unloaded. An admin must load it first.")
                process = self.process
            calculated = arithmetic_answer(messages[-1]["content"])
            if calculated is not None:
                return short_answer_document(calculated, messages[-1]["content"])
            clock_document = current_time_document(messages[-1]["content"])
            if clock_document is not None:
                return clock_document
            prompt = f"<|im_start|>system\n{SYSTEM_PROMPT}<|im_end|>\n"
            for message in messages:
                content = message["content"].replace("<|", "< |")
                prompt += (
                    f'<|im_start|>{message["role"]}\n{content}<|im_end|>\n'
                )
            prompt += "<|im_start|>assistant\n"
            try:
                result = self.request("/completion", {
                    "prompt": prompt,
                    "n_predict": 384,
                    "temperature": 0.0,
                    "top_p": 0.9,
                    "json_schema": SCHEMA,
                    "stop": ["<|im_end|>", "<|endoftext|>"],
                    "cache_prompt": False,
                }, timeout=60)
                document = json.loads(result["content"])
            except (OSError, ValueError, KeyError, TypeError):
                raise ModelError("The model could not complete a JSON reply. Please retry.", 502) from None
            with self.lock:
                if self.process is not process or self.state != "loaded":
                    raise ModelError("The model was unloaded before the reply completed.")
            return format_reply(document, messages[-1]["content"])
        finally:
            self.generation.release()
