"""Provider-independent LLM calls: structured output, retries, pacing and caching."""

import hashlib
import json
import random
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """The call failed for good: invalid output twice, a permanent error, or retries used up."""


class Retryable(Exception):
    """A transient failure (server overloaded, timeout): try again after a pause."""


class RateLimited(Retryable):
    def __init__(self, message: str, retry_after: float | None, per_day: bool,
                 limit: int | None = None):
        super().__init__(message)
        self.retry_after, self.per_day, self.limit = retry_after, per_day, limit


class QuotaExhausted(LLMError):
    """The daily quota is used up; retrying cannot help until it resets (midnight Pacific)."""


@dataclass
class Reply:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0


class Provider(Protocol):
    model: str

    def generate(self, prompt: str, schema: dict, images: list[tuple[str, bytes]]) -> Reply: ...


@dataclass
class Usage:
    model: str
    attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    seconds: float = 0.0
    cached: bool = False


class Cache:
    """Stores raw replies in SQLite. The run number is part of the key, so repeated evaluation
    runs are independent samples rather than one cached answer read several times."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.execute("CREATE TABLE IF NOT EXISTS replies (key TEXT PRIMARY KEY, reply TEXT)")

    @staticmethod
    def key(*parts) -> str:
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()

    def get(self, key: str) -> Reply | None:
        row = self._db.execute("SELECT reply FROM replies WHERE key = ?", (key,)).fetchone()
        return Reply(**json.loads(row[0])) if row else None

    def put(self, key: str, reply: Reply) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO replies VALUES (?, ?)",
                             (key, json.dumps(reply.__dict__)))

    def close(self) -> None:
        self._db.close()


@dataclass
class Client:
    provider: Provider
    cache: Cache | None = None
    max_attempts: int = 5
    base_delay: float = 2.0
    sleep: callable = time.sleep  # replaced in tests
    min_interval: float = 0.0     # seconds between requests; learned from per-minute 429s
    _last_call: float = field(default=0.0, init=False)

    def structured(self, prompt: str, schema: type[T], images: list[tuple[str, bytes]] = (),
                   run: int = 0) -> tuple[T, Usage]:
        """Ask for JSON matching schema. If the first answer is invalid, retry once with the error."""
        usage = Usage(model=self.provider.model)
        reply = self._call(prompt, schema, images, run, usage)
        try:
            return schema.model_validate_json(reply.text), usage
        except ValidationError as error:
            repair = (f"{prompt}\n\nYour previous answer was not valid for the required schema:\n"
                      f"{error}\nAnswer again with JSON that matches the schema exactly.")
            reply = self._call(repair, schema, images, run, usage)
            try:
                return schema.model_validate_json(reply.text), usage
            except ValidationError as again:
                raise LLMError(f"invalid output after one repair attempt: {again}") from again

    def _call(self, prompt, schema, images, run, usage: Usage) -> Reply:
        json_schema = schema.model_json_schema()
        key = Cache.key(self.provider.model, prompt, json_schema,
                        [hashlib.sha256(data).hexdigest() for _, data in images], run)
        if self.cache and (hit := self.cache.get(key)):
            usage.cached = True
            return hit

        last_error = None
        for attempt in range(1, self.max_attempts + 1):
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                self.sleep(wait)
            self._last_call = time.monotonic()
            usage.attempts += 1
            started = time.perf_counter()
            try:
                reply = self.provider.generate(prompt, json_schema, list(images))
            except RateLimited as e:
                last_error = e
                if e.per_day:
                    raise QuotaExhausted(str(e)) from e
                if e.limit:  # pace ourselves to the per-minute limit Google reported
                    self.min_interval = max(self.min_interval, 60 / e.limit)
                delay = e.retry_after or self._backoff(attempt)
            except Retryable as e:
                last_error = e
                delay = self._backoff(attempt)
            else:
                usage.seconds += time.perf_counter() - started
                for name in ("input_tokens", "output_tokens", "thinking_tokens"):
                    setattr(usage, name, getattr(usage, name) + getattr(reply, name))
                if self.cache:
                    self.cache.put(key, reply)
                return reply
            usage.seconds += time.perf_counter() - started
            if attempt < self.max_attempts:
                self.sleep(delay)
        raise LLMError(f"gave up after {self.max_attempts} attempts; last error: {last_error}")

    def _backoff(self, attempt: int) -> float:
        # 2, 4, 8, 16 s ... with jitter so retries from parallel callers do not line up
        return self.base_delay * 2 ** (attempt - 1) * random.uniform(0.75, 1.25)
