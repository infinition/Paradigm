"""Optional bounded-action LLM controller for the local workshop.

Configuration and credentials exist in process memory only. No secret is returned
to the browser, serialized into experiment exports, or logged.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from urllib.parse import urlsplit


class WorkshopProvider:
    def __init__(self, transport=None):
        self._lock = threading.Lock()
        self._config = {"provider": "local", "endpoint": "", "model": "", "key": ""}
        self.transport = transport or self._http

    @staticmethod
    def _http(endpoint, payload, key):
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        request = urllib.request.Request(endpoint, data=json.dumps(payload).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read(2_000_000))

    def public(self):
        with self._lock:
            return {k: v for k, v in self._config.items() if k != "key"} | {"hasKey": bool(self._config["key"])}

    def configure(self, data):
        provider = data.get("provider", "local")
        if provider not in {"local", "deepseek", "ollama", "openai"}:
            raise ValueError("providerInvalid")
        if provider == "local":
            with self._lock:
                self._config = {"provider": "local", "endpoint": "", "model": "", "key": ""}
            return self.public()
        endpoint, model, key = (str(data.get(k, "")).strip() for k in ("endpoint", "model", "key"))
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment or not model or len(model) > 200):
            raise ValueError("providerInvalid")
        with self._lock:
            if not key and endpoint.rstrip("/") == self._config["endpoint"] and provider == self._config["provider"]:
                key = self._config["key"]
            if provider == "deepseek" and not key:
                raise ValueError("providerInvalid")
            self._config = {"provider": provider, "endpoint": endpoint.rstrip("/"), "model": model, "key": key}
        return self.public()

    def decide(self, state, allowed):
        with self._lock:
            config = dict(self._config)
        if config["provider"] == "local":
            return None, {"calls": 0, "tokens": 0, "errors": 0, "latencyMs": 0}
        payload = {
            "model": config["model"], "temperature": 0, "max_tokens": 256, "stream": False,
            "messages": [
                {"role": "system", "content": (
                    "Control a grid robot. Choose one legal move toward the destination while avoiding walls. "
                    "Coordinates are [x,y]; east adds x, west subtracts x, south adds y, north subtracts y. "
                    "Plan around obstacles; do not loop. Return JSON only: {\"action\":\"east\"}. "
                    "The action must be one of allowed_actions. No prose.")},
                {"role": "user", "content": json.dumps({**state, "allowed_actions": allowed})},
            ],
        }
        if config["provider"] == "deepseek":
            payload["thinking"] = {"type": "disabled"}
        start = time.perf_counter()
        usage = {"calls": 1, "tokens": 0, "errors": 0, "latencyMs": 0}
        try:
            response = self.transport(config["endpoint"] + "/chat/completions", payload, config["key"])
            raw_usage = response.get("usage") or {}
            usage["tokens"] = max(0, int(raw_usage.get("total_tokens") or
                                             (raw_usage.get("prompt_tokens", 0) + raw_usage.get("completion_tokens", 0))))
            content = response["choices"][0]["message"]["content"].strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            action = json.loads(content)["action"]
            if action not in allowed:
                raise ValueError("invalid_action")
        except Exception:
            action, usage["errors"] = None, 1
        usage["latencyMs"] = (time.perf_counter() - start) * 1000
        return action, usage
