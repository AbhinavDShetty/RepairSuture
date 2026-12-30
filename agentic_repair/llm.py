"""Minimal client for any OpenAI-compatible chat completions endpoint."""
import json
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class LLMError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # never forward the API key to another host


class LLM:
    def __init__(self, base_url, model, api_key="", timeout=300, retries=3):
        parts = urlsplit(base_url)
        local = parts.hostname in ("localhost", "127.0.0.1", "::1")
        if parts.scheme != "https" and not (parts.scheme == "http" and local):
            raise LLMError("llm-base-url must use https (http is allowed for localhost only)")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model, self.api_key, self.timeout, self.retries = model, api_key, timeout, retries
        self._open = urllib.request.build_opener(_NoRedirect).open

    def chat(self, system, user):
        body = json.dumps({"model": self.model, "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "agentic-repair"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        for attempt in range(self.retries + 1):
            try:
                with self._open(urllib.request.Request(self.url, body, headers), timeout=self.timeout) as r:
                    content = json.load(r)["choices"][0]["message"]["content"]
                if not content:
                    raise LLMError("the model returned an empty reply")
                return content
            except urllib.error.HTTPError as e:
                error = f"HTTP {e.code}: {e.read(500).decode('utf-8', 'replace')}"
                if e.code != 429 and e.code < 500:
                    break
            except (KeyError, IndexError, TypeError, ValueError) as e:
                error = f"unexpected response: {e!r}"
                break
            except OSError as e:
                error = str(e)
            if attempt < self.retries:
                time.sleep(2 ** (attempt + 1))
        raise LLMError(f"LLM request failed: {error}")


def parse_json(reply):
    """Read the JSON object in a reply, tolerating prose or code fences around it."""
    start = reply.find("{")
    while start != -1:
        try:
            value, _ = json.JSONDecoder(strict=False).raw_decode(reply, start)
            return value
        except ValueError:
            start = reply.find("{", start + 1)
    raise ValueError("the reply contained no valid JSON object")
