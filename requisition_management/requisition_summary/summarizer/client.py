import json
import logging

import httpx
from django.conf import settings

from .prompt import RESPONSE_SCHEMA

logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 3.2
# One context size for every call. Ollama reloads the model whenever num_ctx changes, and
# a reload requested while other prompts are in flight stalled those prompts past the
# timeout (a date whose chunks straddled 2048/4096 lost every 4096 chunk to the template).
# The instructions and examples alone are ~1,500 tokens, so 4096 fits a full chunk.
BASE_CONTEXT = 4096
# A cap, not a target: a merged item's combined purpose runs longer, and a reply cut off
# by num_predict is invalid JSON that sends the whole chunk to the template.
TOKENS_PER_PHRASE = 64


class SummarizerUnavailable(Exception):
    """Ollama can't be reached or the model isn't installed."""


def summarizer_config():
    return settings.REQUISITION_SUMMARIZER


class OllamaClient:
    """
    Talks to Ollama's native API rather than its OpenAI-compatible one: only the
    native endpoint honours num_ctx / num_predict / keep_alive and JSON-schema output,
    and those are what keep a small model fast and on-format.
    """

    def __init__(self, config=None, transport=None):
        self.config = config or summarizer_config()
        self.model = self.config["MODEL"]
        self.cpu_only = self.config.get("DEVICE", "auto") == "cpu"
        # Raised by the engine once it knows the model runs on CPU.
        self.request_timeout = self.config["TIMEOUT"]
        self._http = httpx.Client(
            base_url=self.config["OLLAMA_BASE_URL"],
            timeout=httpx.Timeout(self.config["TIMEOUT"], connect=5.0),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            transport=transport,
        )

    def close(self):
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @staticmethod
    def _context_window(messages, n_items):
        prompt_tokens = sum(len(m["content"]) for m in messages) / CHARS_PER_TOKEN
        needed = prompt_tokens + n_items * TOKENS_PER_PHRASE + 64
        # Grows only for an unusually large chunk; otherwise every call shares BASE_CONTEXT.
        for size in (BASE_CONTEXT, 8192):
            if needed <= size:
                return size
        return 16384

    def _get(self, path):
        try:
            response = self._http.get(path)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise SummarizerUnavailable(f"Ollama is not reachable at {self.config['OLLAMA_BASE_URL']}: {exc}") from exc

    def running_models(self):
        return self._get("/api/ps").get("models", [])

    def ensure_loaded(self):
        """Load the model (an empty generate call) so its placement can be inspected."""
        installed = {m.get("name") for m in self._get("/api/tags").get("models", [])}
        if self.model not in installed and f"{self.model}:latest" not in installed:
            raise SummarizerUnavailable(f"Model '{self.model}' is not installed in Ollama. Run: ollama pull {self.model}")
        try:
            self._load()
        except httpx.TimeoutException:
            # Ollama can wedge on a reload (seen on 0.34 after parallel prompts each asked for a
            # new num_ctx): every request needing that reload then hangs, even alone. Unloading
            # the model clears it.
            logger.warning(f"Loading '{self.model}' timed out; unloading it and trying once more")
            try:
                self._http.post("/api/generate", json={"model": self.model, "keep_alive": 0}, timeout=30).raise_for_status()
                self._load()
            except httpx.HTTPError as exc:
                raise SummarizerUnavailable(f"Ollama could not load '{self.model}': {exc}") from exc
        except httpx.HTTPError as exc:
            raise SummarizerUnavailable(f"Ollama could not load '{self.model}': {exc}") from exc

    def _load(self):
        self._http.post(
            "/api/generate",
            # Loaded at the context the prompts will ask for, so the first one doesn't reload it.
            json={"model": self.model, "keep_alive": self.config["KEEP_ALIVE"],
                  "options": {"num_ctx": BASE_CONTEXT, **self._device_options()}},
            timeout=max(self.config["TIMEOUT"], 90),  # a cold load from disk can be slow
        ).raise_for_status()

    def _device_options(self):
        return {"num_gpu": 0} if self.cpu_only else {}

    def phrase_items(self, messages, n_items, retry=False):
        """One chat call -> {id: text}. Raises httpx / ValueError on transport or format errors."""
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": RESPONSE_SCHEMA,
            "keep_alive": self.config["KEEP_ALIVE"],
            "options": {
                "temperature": 0.55 if retry else 0.2,
                "top_p": 0.9,
                "seed": 23 if retry else 7,
                "num_ctx": self._context_window(messages, n_items),
                "num_predict": n_items * TOKENS_PER_PHRASE + 64,
                **self._device_options(),
            },
        }
        response = self._http.post("/api/chat", json=payload, timeout=self.request_timeout)
        response.raise_for_status()
        content = response.json().get("message", {}).get("content", "")
        lines = json.loads(content).get("lines", [])
        result = {}
        for line in lines:
            try:
                result[int(line["id"])] = str(line["text"])
            except (KeyError, TypeError, ValueError):
                continue
        return result
