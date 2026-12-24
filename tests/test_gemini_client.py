"""GeminiClient retry and fallback logic, without calling Google."""

import time

import httpx2
import pytest
from google.genai import errors

from src.analyzer import GeminiClient


def ask(client, timeout=40, seconds=150):
    return client.generate_json("p", timeout=timeout, deadline=time.monotonic() + seconds)


def busy():
    return errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})


def make_client(monkeypatch, responses, fallbacks="backup-model"):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "main-model")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", fallbacks)
    client = GeminiClient()
    client.delays = [0]
    calls = []

    def fake_call(model, prompt, timeout):
        calls.append(model)
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    client._call = fake_call
    return client, calls


def test_retries_then_succeeds_on_main_model(monkeypatch):
    client, calls = make_client(monkeypatch, [busy(), "{}"])
    assert ask(client) == "{}"
    assert calls == ["main-model", "main-model"]


def test_falls_back_when_main_model_stays_busy(monkeypatch):
    client, calls = make_client(monkeypatch, [busy(), busy(), "ok"])
    assert ask(client) == "ok"
    assert calls == ["main-model"] * 2 + ["backup-model"]


def test_raises_when_all_models_busy(monkeypatch):
    client, calls = make_client(monkeypatch, [busy()] * 4)
    with pytest.raises(errors.ServerError):
        ask(client)
    assert len(calls) == 4


def test_auth_error_is_raised_at_once(monkeypatch):
    bad = errors.ClientError(403, {"error": {"code": 403, "message": "denied", "status": "PERMISSION_DENIED"}})
    client, calls = make_client(monkeypatch, [bad])
    with pytest.raises(errors.ClientError):
        ask(client)
    assert calls == ["main-model"]


def test_unknown_model_moves_to_next(monkeypatch):
    missing = errors.ClientError(404, {"error": {"code": 404, "message": "not found", "status": "NOT_FOUND"}})
    client, calls = make_client(monkeypatch, [missing, "ok"])
    assert ask(client) == "ok"
    assert calls == ["main-model", "backup-model"]


def test_daily_quota_skips_model_for_rest_of_run(monkeypatch):
    daily = errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                               "message": "Quota exceeded: requests per day limit"}})
    client, calls = make_client(monkeypatch, [daily, "first", "second"])
    assert ask(client) == "first"
    assert ask(client) == "second"
    assert calls == ["main-model", "backup-model", "backup-model"]


def test_thinking_rejection_retries_without_it(monkeypatch):
    bad = errors.ClientError(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                             "message": "thinking_level is not supported"}})
    client, calls = make_client(monkeypatch, [bad, "ok"])
    assert ask(client) == "ok"
    assert calls == ["main-model", "main-model"]
    assert "main-model" in client.no_thinking


def test_timeout_moves_to_next_model_without_retry(monkeypatch):
    timeout = errors.ServerError(504, {"error": {"code": 504, "message": "deadline", "status": "DEADLINE_EXCEEDED"}})
    client, calls = make_client(monkeypatch, [timeout, "ok"])
    assert ask(client) == "ok"
    assert calls == ["main-model", "backup-model"]


def test_default_model_chain(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS", raising=False)
    assert GeminiClient().models == [
        "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"]


def test_timed_out_model_is_skipped_for_rest_of_run(monkeypatch):
    timeout = errors.ServerError(504, {"error": {"code": 504, "message": "deadline", "status": "DEADLINE_EXCEEDED"}})
    client, calls = make_client(monkeypatch, [timeout, "first", "second"])
    assert ask(client) == "first"
    assert ask(client) == "second"
    assert calls == ["main-model", "backup-model", "backup-model"]


def test_timeout_on_our_side_moves_to_next_model(monkeypatch):
    # The SDK lets its HTTP client's own timeout through; it is not an APIError.
    client, calls = make_client(monkeypatch, [httpx2.ReadTimeout("slow"), "first", "second"])
    assert ask(client) == "first"
    assert ask(client) == "second"
    assert calls == ["main-model", "backup-model", "backup-model"]


def test_network_error_is_retried(monkeypatch):
    client, calls = make_client(monkeypatch, [httpx2.ConnectError("reset"), "ok"])
    assert ask(client) == "ok"
    assert calls == ["main-model", "main-model"]


def slow_models(monkeypatch, client):
    """Every request uses its whole timeout, on a fake clock."""
    now = [0.0]
    waits = []
    monkeypatch.setattr("src.analyzer.time.monotonic", lambda: now[0])

    def slow_call(model, prompt, timeout):
        waits.append(timeout)
        now[0] += timeout
        raise httpx2.ReadTimeout("slow")

    client._call = slow_call
    return now, waits


def test_all_models_slow_stays_inside_the_time_limit(monkeypatch):
    client, _ = make_client(monkeypatch, [], fallbacks="b,c,d")
    now, waits = slow_models(monkeypatch, client)
    with pytest.raises(httpx2.ReadTimeout):
        client.generate_json("p", timeout=40, deadline=150)
    assert waits == [40, 40, 40, 30]
    assert now[0] == 150
    assert client.used_up == {"main-model", "b", "c"}  # d never got its full time


def test_no_request_is_started_after_the_deadline(monkeypatch):
    client, calls = make_client(monkeypatch, ["ok"])
    with pytest.raises(TimeoutError):
        ask(client, seconds=5)
    assert calls == []


def test_timeout_reaches_the_sdk_in_milliseconds(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    client = GeminiClient()
    seen = {}

    class Models:
        def generate_content(self, **kwargs):
            seen.update(kwargs)
            return type("Response", (), {"text": "{}"})()

    client.client = type("Client", (), {"models": Models()})()
    assert ask(client) == "{}"
    assert seen["config"]["http_options"] == {"timeout": 40_000}
