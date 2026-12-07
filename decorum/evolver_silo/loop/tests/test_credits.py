"""`loop/credits.py`: the key, credit and model-server check of an explore run before its paid steps: one tiny
request with the proposer's key, and `GET <api_base>/models` on each model server of the team (a server that does
not answer is a refusal: every team run would be lost). Free: every request goes to a fake `urlopen` (the opener
passed in, or `urllib.request.urlopen` replaced by one that fails the test); no network, no real key."""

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


def models_response(*ids: str) -> Response:
    """What a model server answers to `GET /models`: the models it serves."""
    return Response(body=json.dumps({"object": "list", "data": [{"id": i, "object": "model"} for i in ids]}).encode())


def is_server(req: urllib.request.Request) -> bool:
    return req.get_method() == "GET" and req.full_url.endswith("/models")


class Opener:
    """Records each request; answers with `answer(request)` (a Response, or an exception to raise). By default the
    proposer's API accepts the request and a model server lists the team's model. `proposer` and `server` answer
    the two kinds of request apart."""

    def __init__(self, answer=None, *, proposer=None, server=None):
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float] = []
        to_proposer = proposer or answer or (lambda req: Response())
        to_server = server or answer or (lambda req: models_response(TEAM))
        self.answer = lambda req: to_server(req) if is_server(req) else to_proposer(req)

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        self.timeouts.append(timeout)
        got = self.answer(req)
        if isinstance(got, BaseException):
            raise got
        return got

    def bodies(self) -> list[dict]:
        return [json.loads(r.data) for r in self.requests if r.data is not None]

    def urls(self) -> list[tuple[str, str]]:
        return [(r.get_method(), r.full_url) for r in self.requests]


def http_error(code: int, body: dict | str) -> urllib.error.HTTPError:
    raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
    return urllib.error.HTTPError(credits.OPENAI_URL, code, "error", {}, io.BytesIO(raw))


TEAM = "qwen-team"  # the served model name of the team's model `local/qwen-team`
SERVER = "http://127.0.0.1:8101/v1"
SILO_KEY = "sk-silo-TESTKEY000000000000000000"
WHO = f"model server {SERVER} (model {TEAM}, key SILO_API_KEY)"
PROPOSER = "OpenAI (model gpt-6.2-sol, key OPENAI_API_KEY)"


def cfg(model=f"local/{TEAM}", api_base: str | None = SERVER, backend="local", proposer="codex") -> dict:
    p = {"kind": "fake", "model": "fake-proposer"} if proposer == "fake" else \
        {"kind": "claude_code", "cli": proposer, "model": "gpt-6.2-sol" if proposer == "codex" else "claude-x",
         "key_env": "OPENAI_API_KEY" if proposer == "codex" else "ANTHROPIC_API_KEY"}
    trials = {"manager_model": model, "worker_model": model, **({"api_base": api_base} if api_base else {})}
    return {"backend": backend, "trials": trials, "proposer": p}


ENV = {"OPENAI_API_KEY": KEY, "SILO_API_KEY": SILO_KEY}


def everything_printed(result: credits.Result) -> str:
    return "\n".join(result.lines + result.warnings + result.refusals)


def test_ok_one_request_with_the_proposers_key_and_one_per_model_server(tmp_path):
    opener = Opener()
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=opener)
    assert result.ok and not result.warnings
    assert opener.urls() == [("POST", "https://api.openai.com/v1/responses"), ("GET", f"{SERVER}/models")]
    proposer, server = opener.requests
    assert opener.bodies() == [{"model": "gpt-6.2-sol", "input": "ping", "max_output_tokens": 16}]
    assert proposer.get_header("Authorization") == f"Bearer {KEY}" and opener.timeouts == [30, 30]
    assert server.get_header("Authorization") == f"Bearer {SILO_KEY}" and server.data is None  # a free request
    assert result.lines == [f"{PROPOSER}: ok", f"{WHO}: ok"]
    assert KEY not in everything_printed(result) and SILO_KEY not in everything_printed(result)


def test_every_model_server_of_the_run_is_asked_once(tmp_path):
    """`trials.api_base` names several servers separated by commas (spaces and a trailing slash dropped, a repeated
    address asked once); without it the environment's SILO_API_BASE; a local server needs no key (`EMPTY`)."""
    opener = Opener()
    bases = "http://a:8101/v1, http://b:8102/v1/ ,http://a:8101/v1"
    result = credits.check(cfg(api_base=bases), tmp_path / ".env", environ={"OPENAI_API_KEY": KEY}, opener=opener)
    assert result.ok
    assert opener.urls()[1:] == [("GET", "http://a:8101/v1/models"), ("GET", "http://b:8102/v1/models")]
    assert {r.get_header("Authorization") for r in opener.requests[1:]} == {"Bearer EMPTY"}
    assert credits.servers(cfg(api_base=None), {"SILO_API_BASE": "http://env:9000/v1"}) == ["http://env:9000/v1"]
    assert credits.servers(cfg(api_base=None), {}) == []
    assert credits.team_model(cfg(), {}) == ("local", TEAM)
    assert credits.team_model({"trials": {}}, {"AUTHORITY_MODEL": "openai/gpt-6-luna"}) == ("openai", "gpt-6-luna")


def test_no_credits_refuses_with_the_apis_message(tmp_path):
    opener = Opener(proposer=lambda req: http_error(429, NO_CREDITS))
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=opener)
    assert not result.ok and len(result.refusals) == 1
    text = result.refusals[0]
    assert text.startswith(f"{PROPOSER}: the account has no credits left")
    assert "HTTP 429 insufficient_quota: You have no credits remaining." in text
    assert "Add credits to the OpenAI account" in text and KEY not in text
    assert result.lines == [f"{WHO}: ok"]  # the servers are still asked, so every problem is reported at once


@pytest.mark.parametrize("code, body", [
    (402, {"error": {"message": "Payment required"}}),
    (429, {"error": {"message": "Your account org-x is suspended, please check your plan and billing details",
                     "type": "exceeded_current_quota_error"}}),
    (400, {"error": {"message": "Your credit balance is too low", "type": "invalid_request_error"}}),
])
def test_other_no_credit_answers_refuse(tmp_path, code, body):
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV,
                           opener=Opener(proposer=lambda req: http_error(code, body)))
    assert not result.ok and "no credits left" in result.refusals[0] and f"HTTP {code}" in result.refusals[0]
    assert len(result.refusals) == 1


@pytest.mark.parametrize("code", [401, 403])
def test_a_refused_key_refuses_and_its_text_is_masked(tmp_path, code):
    body = {"error": {"message": "Incorrect API key provided: sk-proj-TEST****abcd. You can find your API key at "
                                 "https://platform.openai.com/account/api-keys.", "code": "invalid_api_key"}}
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV,
                           opener=Opener(proposer=lambda req: http_error(code, body)))
    assert not result.ok and len(result.refusals) == 1
    text = result.refusals[0]
    assert f"refused the key: HTTP {code} invalid_api_key: Incorrect API key provided: sk-***" in text
    assert "TEST****abcd" not in text and "Fix OPENAI_API_KEY" in text


@pytest.mark.parametrize("answer, words", [
    (lambda req: socket.timeout("timed out"), "could not be reached (TimeoutError"),
    (lambda req: urllib.error.URLError(OSError("nodename nor servname provided")), "could not be reached (URLError"),
    (lambda req: http_error(500, {"error": {"message": "server error"}}), "answered HTTP 500"),
    (lambda req: http_error(503, "<html>unavailable</html>"), "answered HTTP 503"),
    (lambda req: http_error(429, {"error": {"message": "Rate limit reached for gpt-6.2-sol on requests per min",
                                            "type": "requests", "code": "rate_limit_exceeded"}}), "answered HTTP 429"),
    (lambda req: http_error(404, {"error": {"message": "The model does not exist"}}), "answered HTTP 404"),
])
def test_transient_trouble_is_a_warning(tmp_path, answer, words):
    """Trouble reaching the proposer's API is a warning: the session itself will show whether it works."""
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=Opener(proposer=answer))
    assert result.ok and len(result.warnings) == 1 and words in result.warnings[0], result.warnings
    assert result.warnings[0].endswith("going on")


# ---------------------------------------------------------------------------------------- the team's model server
@pytest.mark.parametrize("answer, words", [
    (lambda req: urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")), "does not answer (URLError"),
    (lambda req: socket.timeout("timed out"), "does not answer (TimeoutError"),
    (lambda req: urllib.error.URLError(OSError("nodename nor servname provided")), "does not answer (URLError"),
    (lambda req: ConnectionResetError(54, "Connection reset by peer"), "does not answer (ConnectionResetError"),
])
def test_a_model_server_that_does_not_answer_is_a_refusal(tmp_path, answer, words):
    """Unlike the proposer's API: with the server down every team run of the round would be lost, so the run stops
    before anything is spent."""
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=Opener(server=answer))
    assert not result.ok and len(result.refusals) == 1 and not result.warnings
    text = result.refusals[0]
    assert text.startswith(f"{WHO} {words}") and "every team run would be lost" in text
    assert "Start the server or fix --api-base" in text and SILO_KEY not in text
    assert result.lines == [f"{PROPOSER}: ok"]


def test_one_server_of_two_down_refuses_and_names_it(tmp_path):
    down = lambda req: urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")) \
        if "b:8102" in req.full_url else models_response(TEAM)  # noqa: E731
    result = credits.check(cfg(api_base="http://a:8101/v1,http://b:8102/v1"), tmp_path / ".env", environ=ENV,
                           opener=Opener(server=down))
    assert [r.split(" (model")[0] for r in result.refusals] == ["model server http://b:8102/v1"]
    assert f"model server http://a:8101/v1 (model {TEAM}, key SILO_API_KEY): ok" in result.lines


@pytest.mark.parametrize("code, words, fix", [
    (401, "refused the key: HTTP 401 invalid_api_key: Incorrect API key provided: sk-***", "Fix SILO_API_KEY"),
    (403, "refused the key: HTTP 403 invalid_api_key", "Fix SILO_API_KEY"),
    (402, "the account has no credits left: HTTP 402", "Add credits"),
    (429, "the account has no credits left: HTTP 429", "Add credits"),
])
def test_a_model_server_that_refuses_the_key_or_has_no_credits_is_a_refusal(tmp_path, code, words, fix):
    body = {"error": {"message": "Incorrect API key provided: sk-silo-TEST****0000.", "code": "invalid_api_key"}} \
        if code in (401, 403) else {"error": {"message": "Budget exceeded: no credit balance left"}}
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV,
                           opener=Opener(server=lambda req: http_error(code, body)))
    assert not result.ok and len(result.refusals) == 1
    assert words in result.refusals[0] and fix in result.refusals[0] and result.refusals[0].startswith(WHO)
    assert "TEST****0000" not in result.refusals[0] and SILO_KEY not in result.refusals[0]


@pytest.mark.parametrize("answer, words", [
    (lambda req: http_error(500, {"error": {"message": "server error"}}), "answered HTTP 500: server error to GET /models"),
    (lambda req: http_error(404, "<html>not found</html>"), "answered HTTP 404"),
    (lambda req: Response(status=302, body=b""), "answered HTTP 302 to GET /models"),
    (lambda req: models_response("another-model", "qwen-team-awq"), "answers but does not list the model (it lists "
                                                                    "another-model, qwen-team-awq)"),
])
def test_a_model_server_that_answers_oddly_is_a_warning(tmp_path, answer, words):
    """It answers, so the team runs may work: an error that is not about the key or credits, or a list without the
    model (some servers list aliases), is a warning and the run goes on."""
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=Opener(server=answer))
    assert result.ok and len(result.warnings) == 1 and words in result.warnings[0], result.warnings
    assert result.warnings[0].startswith(WHO) and "going on" in result.warnings[0]


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"data": "x"}', b'{"object": "list"}'])
def test_a_models_list_the_check_cannot_read_passes(tmp_path, body):
    result = credits.check(cfg(), tmp_path / ".env", environ=ENV, opener=Opener(server=lambda req: Response(body=body)))
    assert result.ok and not result.warnings and f"{WHO}: ok" in result.lines


def test_the_servers_key_is_read_by_name_from_the_env_file(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"OPENAI_API_KEY={KEY}\nexport SILO_API_KEY='{SILO_KEY}'\n")
    opener = Opener()
    assert credits.check(cfg(), env_file, environ={}, opener=opener).ok
    assert [r.get_header("Authorization") for r in opener.requests] == [f"Bearer {KEY}", f"Bearer {SILO_KEY}"]


def test_fake_backend_and_fake_proposer_make_no_request(tmp_path):
    result = credits.check(cfg(backend="fake", proposer="fake"), tmp_path / ".env", environ={})  # urlopen would fail
    assert result.ok and not result.warnings
    assert result.lines == ["trial models not checked: backend fake (free)",
                            "proposer not checked: proposer fake (free)"]
    opener = Opener()
    only_proposer = credits.check(cfg(backend="fake"), tmp_path / ".env", environ=ENV, opener=opener)
    assert only_proposer.ok and opener.bodies() == [{"model": "gpt-6.2-sol", "input": "ping", "max_output_tokens": 16}]
    assert opener.urls() == [("POST", "https://api.openai.com/v1/responses")]  # no server of a fake backend is asked


def test_the_scripted_stand_in_has_no_server_to_ask(tmp_path):
    """`scripted/scripted` calls no model: no request to a server, whatever `api_base` says; a real model with a
    fake proposer asks its server only."""
    scripted = credits.check(cfg("scripted/scripted", proposer="fake"), tmp_path / ".env", environ={})
    assert scripted.ok and scripted.lines == ["team model not checked: scripted/scripted calls no model (free)",
                                              "proposer not checked: proposer fake (free)"]
    opener = Opener()
    real = credits.check(cfg(proposer="fake"), tmp_path / ".env", environ=ENV, opener=opener)
    assert real.ok and opener.urls() == [("GET", f"{SERVER}/models")]
    assert real.lines == ["proposer not checked: proposer fake (free)", f"{WHO}: ok"]


def test_a_proposer_of_an_unknown_provider_is_skipped_with_a_note(tmp_path):
    """No endpoint is guessed for a proposer that is not on OpenAI; the team's server is asked whatever the provider
    label of its model (every provider's model is called through `api_base` with SILO_API_KEY)."""
    opener = Opener(server=lambda req: models_response("x/y"))
    result = credits.check(cfg("openrouter/x/y", "https://openrouter.example/v1", proposer="claude"),
                           tmp_path / ".env", environ={}, opener=opener)
    assert result.ok and opener.urls() == [("GET", "https://openrouter.example/v1/models")]
    assert result.lines == ["proposer claude-x not checked: no credit check is known for provider 'anthropic'",
                            "model server https://openrouter.example/v1 (model x/y, key SILO_API_KEY): ok"]


def test_the_key_is_read_by_name_from_the_env_file_and_a_missing_key_refuses(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"# keys\nexport OPENAI_API_KEY='{KEY}'\n")
    opener = Opener()
    assert credits.check(cfg(), env_file, environ={}, opener=opener).ok
    assert opener.requests[0].get_header("Authorization") == f"Bearer {KEY}"
    missing = credits.check(cfg(), tmp_path / "none.env", environ={}, opener=Opener())
    assert not missing.ok and "OPENAI_API_KEY is set neither in the environment nor in the env file" in \
        missing.refusals[0]
    assert missing.refusals[0].startswith(PROPOSER) and len(missing.refusals) == 1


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
    start = explore.parser()._subparsers._group_actions[0].choices["start"].format_help()
    assert "one tiny request with the proposer's key" in start and "GET /models on each model" in start
    assert "a server that does not answer stop the run with exit 2" in " ".join(start.split())
