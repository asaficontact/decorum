"""`loop/credits.py`: the credit and key check of an explore run before its paid steps. Free: every request goes to a
fake `urlopen` (the opener passed in, or `urllib.request.urlopen` replaced by one that fails the test); no network,
no real key."""

from __future__ import annotations

import io
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

from loop import credits, explore

KEY = "sk-proj-TESTKEY0000000000000000000000000000abcd"
NO_CREDITS = {"error": {"message": "You have no credits remaining. Add credits to your account to continue using the "
                                   "API.", "type": "insufficient_quota", "param": None, "code": "insufficient_quota"}}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test made a real request")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


class Response:
    def __init__(self, status: int = 200, body: bytes = b'{"id": "resp_1"}'):
        self.status, self.body = status, body

    def read(self) -> bytes:
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Opener:
    """Records each request; answers with `answer(request)` (a Response, or an exception to raise)."""

    def __init__(self, answer=None):
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float] = []
        self.answer = answer or (lambda req: Response())

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        self.timeouts.append(timeout)
        got = self.answer(req)
        if isinstance(got, BaseException):
            raise got
        return got

    def bodies(self) -> list[dict]:
        return [json.loads(r.data) for r in self.requests]


def http_error(code: int, body: dict | str) -> urllib.error.HTTPError:
    raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
    return urllib.error.HTTPError(credits.OPENAI_URL, code, "error", {}, io.BytesIO(raw))


def cfg(manager="openai/gpt-6-luna", worker="openai/gpt-6-luna", backend="local", proposer="codex") -> dict:
    p = {"kind": "fake", "model": "fake-proposer"} if proposer == "fake" else \
        {"kind": "claude_code", "cli": proposer, "model": "gpt-6.2-sol" if proposer == "codex" else "claude-x",
         "key_env": "OPENAI_API_KEY" if proposer == "codex" else "ANTHROPIC_API_KEY"}
    return {"backend": backend, "trials": {"manager_model": manager, "worker_model": worker}, "proposer": p}


ENV = {"OPENAI_API_KEY": KEY, "MOONSHOT_API_KEY": "sk-moon-TESTKEY000000000000000000"}


def everything_printed(result: credits.Result) -> str:
    return "\n".join(result.lines + result.warnings + result.refusals)


def test_ok_one_request_per_provider_and_key(tmp_path):
    opener = Opener()
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=opener)
    assert result.ok and not result.warnings
    assert len(opener.requests) == 1  # Luna trials and the Codex proposer share OPENAI_API_KEY
    req = opener.requests[0]
    assert req.full_url == "https://api.openai.com/v1/responses" and req.get_method() == "POST"
    assert opener.bodies() == [{"model": "gpt-6-luna", "input": "ping", "max_output_tokens": 16}]
    assert req.get_header("Authorization") == f"Bearer {KEY}" and opener.timeouts == [30]
    assert any("OpenAI (model gpt-6-luna, key OPENAI_API_KEY): ok (also covers gpt-6.2-sol)" in l for l in result.lines)
    assert KEY not in everything_printed(result)


def test_kimi_trials_and_the_codex_proposer_make_two_requests(tmp_path):
    opener = Opener()
    result = credits.check(cfg("moonshotai/kimi-k3", "moonshotai/kimi-k2.7-code"), tmp_path / ".env", environ=ENV,
                           opener=opener)
    assert result.ok
    assert [r.full_url for r in opener.requests] == ["https://api.moonshot.ai/v1/chat/completions",
                                                     "https://api.openai.com/v1/responses"]
    assert opener.bodies()[0] == {"model": "kimi-k3", "messages": [{"role": "user", "content": "ping"}],
                                  "max_tokens": 1}
    assert opener.bodies()[1]["model"] == "gpt-6.2-sol"
    assert opener.requests[0].get_header("Authorization") == f"Bearer {ENV['MOONSHOT_API_KEY']}"


def test_no_credits_refuses_with_the_apis_message(tmp_path):
    opener = Opener(lambda req: http_error(429, NO_CREDITS))
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=opener)
    assert not result.ok and len(result.refusals) == 1
    text = result.refusals[0]
    assert text.startswith("OpenAI (model gpt-6-luna, key OPENAI_API_KEY): the account has no credits left")
    assert "HTTP 429 insufficient_quota: You have no credits remaining." in text
    assert "Add credits to the OpenAI account" in text and KEY not in text


@pytest.mark.parametrize("code, body", [
    (402, {"error": {"message": "Payment required"}}),
    (429, {"error": {"message": "Your account org-x is suspended, please check your plan and billing details",
                     "type": "exceeded_current_quota_error"}}),
    (400, {"error": {"message": "Your credit balance is too low", "type": "invalid_request_error"}}),
])
def test_other_no_credit_answers_refuse(tmp_path, code, body):
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=Opener(lambda req: http_error(code, body)))
    assert not result.ok and "no credits left" in result.refusals[0] and f"HTTP {code}" in result.refusals[0]


@pytest.mark.parametrize("code", [401, 403])
def test_a_refused_key_refuses_and_its_text_is_masked(tmp_path, code):
    body = {"error": {"message": "Incorrect API key provided: sk-proj-TEST****abcd. You can find your API key at "
                                 "https://platform.openai.com/account/api-keys.", "code": "invalid_api_key"}}
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=Opener(lambda req: http_error(code, body)))
    assert not result.ok
    text = result.refusals[0]
    assert f"refused the key: HTTP {code} invalid_api_key: Incorrect API key provided: sk-***" in text
    assert "TEST****abcd" not in text and "Fix OPENAI_API_KEY" in text


@pytest.mark.parametrize("answer, words", [
    (lambda req: socket.timeout("timed out"), "could not be reached (TimeoutError"),
    (lambda req: urllib.error.URLError(OSError("nodename nor servname provided")), "could not be reached (URLError"),
    (lambda req: http_error(500, {"error": {"message": "server error"}}), "answered HTTP 500"),
    (lambda req: http_error(503, "<html>unavailable</html>"), "answered HTTP 503"),
    (lambda req: http_error(429, {"error": {"message": "Rate limit reached for gpt-6-luna on requests per min",
                                            "type": "requests", "code": "rate_limit_exceeded"}}), "answered HTTP 429"),
    (lambda req: http_error(404, {"error": {"message": "The model does not exist"}}), "answered HTTP 404"),
])
def test_transient_trouble_is_a_warning(tmp_path, answer, words):
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=Opener(answer))
    assert result.ok and len(result.warnings) == 1 and words in result.warnings[0], result.warnings
    assert result.warnings[0].endswith("going on")


def test_fake_backend_and_fake_proposer_make_no_request(tmp_path):
    result = credits.check(cfg(backend="fake", proposer="fake"), tmp_path / ".env", environ={})  # urlopen would fail
    assert result.ok and not result.warnings
    assert result.lines == ["trial models not checked: backend fake (free)",
                            "proposer not checked: proposer fake (free)"]
    opener = Opener()
    only_proposer = credits.check(cfg(backend="fake"), tmp_path / ".env", environ=ENV, opener=opener)
    assert only_proposer.ok and opener.bodies() == [{"model": "gpt-6.2-sol", "input": "ping", "max_output_tokens": 16}]


def test_unknown_providers_are_skipped_with_a_note(tmp_path):
    opener = Opener()
    result = credits.check(cfg("openrouter/x/y", "openrouter/x/y", proposer="claude"), tmp_path / ".env",
                           environ={}, opener=opener)
    assert result.ok and opener.requests == []
    assert "openrouter/x/y not checked: no credit check is known for provider 'openrouter'" in result.lines
    assert any(l.startswith("proposer claude-x not checked") for l in result.lines)


def test_the_key_is_read_by_name_from_the_env_file_and_a_missing_key_refuses(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"# keys\nexport OPENAI_API_KEY='{KEY}'\n")
    opener = Opener()
    assert credits.check(cfg(), env_file, environ={}, opener=opener).ok
    assert opener.requests[0].get_header("Authorization") == f"Bearer {KEY}"
    missing = credits.check(cfg(), tmp_path / "none.env", environ={}, opener=Opener())
    assert not missing.ok and "OPENAI_API_KEY is set neither in the environment nor in the env file" in \
        missing.refusals[0]


# ---------------------------------------------------------------------------------------- explore's gate
def test_the_gate_prints_and_refuses_with_exit_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(explore, "CREDIT_CHECK", lambda c, f: credits.Result(lines=["a line"], warnings=["w"]))
    explore.credit_gate(cfg(), tmp_path, "round 3")
    out = capsys.readouterr().out
    assert "credit check (round 3): a line" in out and "warning: credit check (round 3): w" in out
    monkeypatch.setattr(explore, "CREDIT_CHECK", lambda c, f: credits.Result(refusals=["OpenAI: no credits"]))
    with pytest.raises(explore.evolve.Exit) as e:
        explore.credit_gate(cfg(), tmp_path, "round 3")
    assert e.value.code == 2 and "refused before anything was spent: OpenAI: no credits" in e.value.message


def test_the_env_file_is_env_file_else_base_forum(tmp_path, monkeypatch):
    monkeypatch.delenv("ENV_FILE", raising=False)
    assert explore.env_file(tmp_path) == tmp_path / "base_forum" / ".env"
    monkeypatch.setenv("ENV_FILE", str(tmp_path / "x.env"))
    assert explore.env_file(tmp_path) == tmp_path / "x.env"


def test_help_says_what_the_check_costs():
    for command in ("start", "continue"):
        with pytest.raises(SystemExit):
            explore.parser().parse_args([command, "--help"])
    text = explore.parser()._subparsers._group_actions[0].choices["continue"].format_help()
    assert "--skip-credit-check" in text and "well under a cent" in text and "--retest" in text
    assert "well under a cent" in explore.parser()._subparsers._group_actions[0].choices["start"].format_help()
