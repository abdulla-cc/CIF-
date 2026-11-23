import json

import pytest
from pydantic import BaseModel

from cif.llm.base import Cache, Client, LLMError, QuotaExhausted, RateLimited, Retryable
from cif.llm.fake import FakeProvider
from cif.llm.gemini import error_from_response


class Answer(BaseModel):
    word: str
    ok: bool


GOOD = '{"word": "hello", "ok": true}'


def client(*script, **kwargs):
    sleeps = []
    c = Client(FakeProvider(*script), sleep=sleeps.append, **kwargs)
    return c, sleeps


def test_valid_answer_first_time():
    c, sleeps = client(GOOD)
    answer, usage = c.structured("say hello", Answer)
    assert answer == Answer(word="hello", ok=True)
    assert (usage.attempts, usage.input_tokens, usage.cached, sleeps) == (1, 10, False, [])


def test_transient_errors_are_retried_with_growing_backoff():
    c, sleeps = client(Retryable("503"), Retryable("timeout"), GOOD)
    answer, usage = c.structured("say hello", Answer)
    assert answer.word == "hello" and usage.attempts == 3
    assert len(sleeps) == 2 and 1.5 <= sleeps[0] <= 2.5 and 3.0 <= sleeps[1] <= 5.0


def test_gives_up_after_max_attempts():
    c, sleeps = client(*[Retryable("503")] * 3, max_attempts=3)
    with pytest.raises(LLMError, match="gave up after 3 attempts; last error: 503"):
        c.structured("say hello", Answer)
    assert len(sleeps) == 2  # no pointless sleep after the last attempt


def test_invalid_output_gets_one_repair_attempt_with_the_error():
    c, _ = client('{"word": "hello"}', GOOD)
    answer, usage = c.structured("say hello", Answer)
    assert answer.ok and usage.attempts == 2
    assert "not valid" in c.provider.prompts[1] and "ok" in c.provider.prompts[1]


def test_invalid_output_twice_is_an_error():
    c, _ = client("not json", '{"word": 3}')
    with pytest.raises(LLMError, match="invalid output"):
        c.structured("say hello", Answer)


def test_per_minute_rate_limit_waits_and_learns_pacing():
    c, sleeps = client(RateLimited("429", retry_after=7.0, per_day=False, limit=10), GOOD)
    c.structured("say hello", Answer)
    assert sleeps[0] == 7.0
    assert c.min_interval == 6.0  # 60 s / 10 requests per minute


def test_daily_quota_stops_immediately():
    c, sleeps = client(RateLimited("429", retry_after=30.0, per_day=True), GOOD)
    with pytest.raises(QuotaExhausted):
        c.structured("say hello", Answer)
    assert sleeps == [] and len(c.provider.script) == 1  # no retry was attempted


def test_cache_reuses_replies_but_separates_runs(tmp_path):
    cache = Cache(tmp_path / "cache.sqlite")
    provider = FakeProvider(GOOD, '{"word": "again", "ok": true}')
    c = Client(provider, cache=cache)
    first, _ = c.structured("say hello", Answer)
    second, usage = c.structured("say hello", Answer)
    third, _ = c.structured("say hello", Answer, run=1)
    cache.close()
    assert usage.cached and second == first
    assert third.word == "again" and len(provider.prompts) == 2


def body(status, details):
    return json.dumps({"error": {"code": 429, "status": status, "message": "quota",
                                 "details": details}}).encode()


def test_gemini_error_mapping():
    per_minute = error_from_response(429, body("RESOURCE_EXHAUSTED", [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "quotaValue": "15"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "21s"}]))
    per_day = error_from_response(429, body("RESOURCE_EXHAUSTED", [
        {"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                         "quotaValue": "500"}]}]))
    assert isinstance(per_minute, RateLimited)
    assert (per_minute.retry_after, per_minute.per_day, per_minute.limit) == (21.0, False, 15)
    assert per_day.per_day and per_day.limit is None
    assert type(error_from_response(503, b'{"error": {"status": "UNAVAILABLE"}}')) is Retryable
    assert type(error_from_response(400, b"not json")) is LLMError
