"""Gemini API adapter over plain HTTPS. The API key is read from GEMINI_API_KEY or the repo's .env."""

import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from cif.llm.base import LLMError, RateLimited, Reply, Retryable

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
ENV_FILE = Path(__file__).resolve().parents[4] / ".env"
TRANSIENT = {500, 502, 503, 504}


def api_key() -> str:
    if key := os.environ.get("GEMINI_API_KEY"):
        return key.strip()
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("GEMINI_API_KEY=") and line.split("=", 1)[1].strip():
                return line.split("=", 1)[1].strip()
    raise LLMError("GEMINI_API_KEY is not set (put it in .env, see .env.example)")


def error_from_response(status: int, body: bytes) -> Exception:
    """Map a Gemini HTTP error to Retryable, RateLimited or LLMError."""
    try:
        error = json.loads(body or b"{}").get("error", {})
    except ValueError:
        error = {}
    message = f"HTTP {status} {error.get('status', '')}: {error.get('message', '')[:300]}"
    if status == 429:
        retry_after, per_day, limit = None, False, None
        for detail in error.get("details", []):
            if detail.get("retryDelay"):
                retry_after = float(detail["retryDelay"].rstrip("s"))
            for violation in detail.get("violations", []):
                per_day = per_day or "PerDay" in violation.get("quotaId", "")
                if str(violation.get("quotaValue", "")).isdigit():
                    limit = int(violation["quotaValue"])
        return RateLimited(message, retry_after, per_day, None if per_day else limit)
    if status in TRANSIENT:
        return Retryable(message)
    return LLMError(message)


class GeminiProvider:
    def __init__(self, model: str, timeout: float = 180.0, temperature: float = 0.0):
        self.model, self.timeout, self.temperature = model, timeout, temperature
        self._key = api_key()

    def generate(self, prompt: str, schema: dict, images: list[tuple[str, bytes]]) -> Reply:
        parts = [{"text": prompt}] + [
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}}
            for mime, data in images
        ]
        body = json.dumps({
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": self.temperature,
                                 "responseMimeType": "application/json",
                                 "responseJsonSchema": schema},
        }).encode()
        request = urllib.request.Request(  # key in a header, never in the URL
            ENDPOINT.format(model=self.model), data=body,
            headers={"x-goog-api-key": self._key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.load(response)
        except urllib.error.HTTPError as e:
            raise error_from_response(e.code, e.read()) from e
        except (TimeoutError, urllib.error.URLError) as e:
            raise Retryable(f"no reply: {e}") from e

        candidates = data.get("candidates") or []
        if not candidates or "content" not in candidates[0]:
            reason = (candidates[0].get("finishReason") if candidates
                      else data.get("promptFeedback", {}).get("blockReason"))
            raise LLMError(f"no answer returned (reason: {reason})")
        usage = data.get("usageMetadata", {})
        return Reply(
            text="".join(p.get("text", "") for p in candidates[0]["content"].get("parts", [])
                         if not p.get("thought")),
            input_tokens=usage.get("promptTokenCount", 0),
            output_tokens=usage.get("candidatesTokenCount", 0),
            thinking_tokens=usage.get("thoughtsTokenCount", 0),
        )
