"""`loop/credits.py`: the key, credit and model-server check of an explore run, before its paid steps
(`loop/explore.py`).

The proposer: one tiny request with its key (`proposer.model` on `proposer.key_env`, unless the proposer is `fake`):

    openai      POST https://api.openai.com/v1/responses  {"model": m, "input": "ping", "max_output_tokens": 16}

A proposer of another provider is skipped with a note (no endpoint is guessed). The request costs a few tokens.

The team's model server (unless the backend is `fake` or the model is `scripted/scripted`): one free request per
address of `trials.api_base`, `GET <address>/models` with the key `SILO_API_KEY` (the environment, else the env
file; `EMPTY` when there is none, which a local server accepts):

- it answers and lists the model: ok; it answers without listing the model: a warning (some servers list aliases);
- it does not answer (connection refused, time-out, DNS): a refusal. Every team run of the round would be lost;
- HTTP 401 or 403, 402, or an error that says the account has no credits: a refusal.

A key is read by name as the loop reads it (`proposer.build_env`): the environment, else the trial environment file
(`$ENV_FILE`). It is sent only in the request's `Authorization` header and never printed or logged; an error message
the API returns is printed with anything that looks like a key masked.

The answer of the proposer's request:

- HTTP 2xx: ok.
- HTTP 401 or 403 (the key is refused), 402, or a 4xx whose error says the account has no credits or quota left
  (OpenAI's `insufficient_quota`, a message about credits, billing or the balance): a refusal. The caller stops
  before anything is spent (exit 2).
- A missing key: a refusal.
- Network errors, timeouts, 5xx, a plain rate limit (429) and any other answer: a warning; the run goes on.
"""

from __future__ import annotations

import json
import os
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

from loop import proposer as proposer_lib

TIMEOUT_SEC = 30
OPENAI_URL = "https://api.openai.com/v1/responses"
MOONSHOT_URL = "https://api.moonshot.ai/v1/chat/completions"
PROVIDER_NAMES = {"openai": "OpenAI", "moonshotai": "Moonshot"}
# the proposer CLI -> the provider of its model (the key is `proposer.key_env`)
CLI_PROVIDERS = {"codex": "openai", "claude": "anthropic"}
NO_CREDIT_CODES = ("insufficient_quota", "exceeded_current_quota_error", "insufficient_balance", "billing_hard_limit")
NO_CREDIT_WORDS = re.compile(r"credit|billing|balance|insufficient|exceeded your current quota|suspended|"
                             r"payment|quota exceeded", re.IGNORECASE)
KEYISH = re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_*.\-]{4,}")
MESSAGE_CHARS = 400

Opener = Callable[..., object]


@dataclass(frozen=True)
class Target:
    """One request: a provider, the key variable, the model pinged and every model of the run on that key."""

    provider: str
    key_env: str
    model: str
    uses: tuple[str, ...]


@dataclass
class Result:
    """The check's answer: `refusals` stop the run (exit 2); `warnings` and `lines` are printed."""

    lines: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    refusals: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.refusals


def targets(cfg: dict, environ: Mapping[str, str] | None = None) -> tuple[list[Target], list[str]]:
    """The requests a run's configuration asks for, and the notes of what is not checked (fake, unknown provider)."""
    environ = os.environ if environ is None else environ
    found: dict[tuple[str, str], list[str]] = {}
    notes: list[str] = []
    if cfg.get("backend") == "fake":
        notes.append("trial models not checked: backend fake (free)")
    elif team_model(cfg, environ)[0] == "scripted":
        notes.append("team model not checked: scripted/scripted calls no model (free)")
    p = cfg.get("proposer") or {}
    if p.get("kind") == "fake":
        notes.append("proposer not checked: proposer fake (free)")
    else:
        provider = CLI_PROVIDERS.get(p.get("cli", "claude"), "")
        if provider not in PROVIDER_NAMES:
            notes.append(f"proposer {p.get('model')} not checked: no credit check is known for provider {provider!r}")
        else:
            uses = found.setdefault((provider, p["key_env"]), [])
            if p["model"] not in uses:
                uses.append(p["model"])
    return [Target(prov, key_env, uses[0], tuple(uses)) for (prov, key_env), uses in found.items()], notes


def team_model(cfg: dict, environ: Mapping[str, str]) -> tuple[str, str]:
    """(provider, model name) of the team's model: `trials.manager_model`, else `AUTHORITY_MODEL`."""
    model = (cfg.get("trials") or {}).get("manager_model") or environ.get("AUTHORITY_MODEL") \
        or proposer_lib.TRIAL_MODEL_DEFAULTS["AUTHORITY_MODEL"]
    provider, _, name = str(model).partition("/")
    return provider, name


def servers(cfg: dict, environ: Mapping[str, str]) -> list[str]:
    """The model server addresses a real run's team runs call: `trials.api_base`, else `SILO_API_BASE`; none for a
    fake backend or the scripted stand-in."""
    if cfg.get("backend") == "fake" or team_model(cfg, environ)[0] == "scripted":
        return []
    bases = str((cfg.get("trials") or {}).get("api_base") or environ.get("SILO_API_BASE") or "")
    return list(dict.fromkeys(b.strip().rstrip("/") for b in bases.split(",") if b.strip()))


def check_server(base: str, model: str, key: str, opener: Opener) -> tuple[str, str]:
    """('ok' | 'refuse' | 'warn', what to print) for one model server: `GET <base>/models`."""
    who = f"model server {base} (model {model}, key {proposer_lib.TRIAL_KEY})"
    req = urllib.request.Request(f"{base}/models", method="GET", headers={"Authorization": f"Bearer {key}"})
    try:
        with opener(req, timeout=TIMEOUT_SEC) as response:
            status = getattr(response, "status", 200)
            raw = response.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except OSError:
            body = b""
        code, message = _error(body or b"")
        message = _mask(" ".join(message.split()), key)[:MESSAGE_CHARS]
        shown = f"HTTP {e.code}" + (f" {code}" if code else "") + (f": {message}" if message else "")
        if e.code in (401, 403):
            return "refuse", (f"{who} refused the key: {shown}. Fix {proposer_lib.TRIAL_KEY} in the environment or "
                              "in the env file (ENV_FILE), then run the command again")
        if _no_credit(e.code, code, message):
            return "refuse", f"{who}: the account has no credits left: {shown}. Add credits, then run the command again"
        return "warn", f"{who} answered {shown} to GET /models (not a key or credit problem); going on"
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError) as e:
        reason = getattr(e, "reason", None) or e
        return "refuse", (f"{who} does not answer ({type(e).__name__}: {_mask(str(reason), key)}): every team run "
                          "would be lost. Start the server or fix --api-base, then run the command again")
    if not 200 <= status < 300:
        return "warn", f"{who} answered HTTP {status} to GET /models; going on"
    try:
        listed = [str(m.get("id")) for m in json.loads(raw.decode("utf-8", errors="replace")).get("data", [])
                  if isinstance(m, dict)]
    except (ValueError, AttributeError):
        listed = []
    if listed and model not in listed:
        return "warn", (f"{who} answers but does not list the model (it lists {', '.join(listed[:5])}); going on: "
                        "check --model if the team runs fail")
    return "ok", f"{who}: ok"


def read_key(name: str, env_file: Path, environ: Mapping[str, str]) -> str:
    """The key by name, as the loop reads the proposer key: the environment, else the env file (never passed on)."""
    if environ.get(name):
        return environ[name]
    try:
        return proposer_lib._read_env_file(env_file).get(name, "")
    except proposer_lib.EnvironmentRefused:
        return ""


def team_key(env_file: Path, environ: Mapping[str, str]) -> str:
    """The key the team's model server is called with: `SILO_API_KEY`, and when that is `env:NAME` the variable NAME
    (as silo/run_silo.py reads it). Empty when unset."""
    key = read_key(proposer_lib.TRIAL_KEY, env_file, environ)
    return read_key(key[4:], env_file, environ) if key.startswith("env:") else key


def request(target: Target) -> tuple[str, dict]:
    if target.provider == "openai":
        return OPENAI_URL, {"model": target.model, "input": "ping", "max_output_tokens": 16}
    return MOONSHOT_URL, {"model": target.model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}


def _mask(text: str, key: str) -> str:
    if key:
        text = text.replace(key, "***")
    return KEYISH.sub(lambda m: f"{m.group(1)}-***", text)


def _error(body: bytes) -> tuple[str, str]:
    """(code or type, message) of an API error body, read leniently."""
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError:
        return "", body.decode("utf-8", errors="replace").strip()
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        code = err.get("code") or err.get("type") or ""
        return str(code), str(err.get("message") or "")
    if isinstance(err, str):
        return "", err
    return "", str(data.get("message") or "") if isinstance(data, dict) else ""


def _no_credit(status: int, code: str, message: str) -> bool:
    if status == 402:
        return True
    if not 400 <= status < 500:
        return False
    return code in NO_CREDIT_CODES or bool(NO_CREDIT_WORDS.search(message))


def check_one(target: Target, key: str, opener: Opener) -> tuple[str, str]:
    """('ok' | 'refuse' | 'warn', what to print) for one request."""
    who = f"{PROVIDER_NAMES[target.provider]} (model {target.model}, key {target.key_env})"
    url, body = request(target)
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with opener(req, timeout=TIMEOUT_SEC) as response:
            status = getattr(response, "status", 200)
            response.read()
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
        except OSError:
            raw = b""
        code, message = _error(raw or b"")
        message = _mask(" ".join(message.split()), key)[:MESSAGE_CHARS]
        shown = f"HTTP {e.code}" + (f" {code}" if code else "") + (f": {message}" if message else "")
        if e.code in (401, 403):
            return "refuse", (f"{who} refused the key: {shown}. Fix {target.key_env} in the environment or in the "
                              "env file (ENV_FILE), then run the command again")
        if _no_credit(e.code, code, message):
            return "refuse", (f"{who}: the account has no credits left: {shown}. Add credits to the "
                              f"{PROVIDER_NAMES[target.provider]} account (or fix {target.key_env}), then run the "
                              "command again")
        return "warn", f"{who} answered {shown} (not a key or credit problem); going on"
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError) as e:
        reason = getattr(e, "reason", None) or e
        return "warn", f"{who} could not be reached ({type(e).__name__}: {_mask(str(reason), key)}); going on"
    if 200 <= status < 300:
        return "ok", f"{who}: ok"
    return "warn", f"{who} answered HTTP {status}; going on"


def check(cfg: dict, env_file: Path, *, environ: Mapping[str, str] | None = None,
          opener: Opener | None = None) -> Result:
    """The check of one run configuration (see the module text). Makes no request for a fake backend and a fake
    proposer."""
    environ = os.environ if environ is None else environ
    opener = opener or urllib.request.urlopen
    result = Result()
    found, notes = targets(cfg, environ)
    result.lines += notes
    for target in found:
        key = read_key(target.key_env, Path(env_file), environ)
        who = f"{PROVIDER_NAMES[target.provider]} (model {target.model}, key {target.key_env})"
        if not key:
            result.refusals.append(f"{who}: {target.key_env} is set neither in the environment nor in the env file "
                                   f"{env_file}; set it there, then run the command again")
            continue
        verdict, text = check_one(target, key, opener)
        if verdict == "ok":
            result.lines.append(text + (f" (also covers {', '.join(target.uses[1:])})" if len(target.uses) > 1 else ""))
        elif verdict == "warn":
            result.warnings.append(text)
        else:
            result.refusals.append(text)
    model = team_model(cfg, environ)[1]
    key = team_key(Path(env_file), environ) or "EMPTY"
    for base in servers(cfg, environ):
        verdict, text = check_server(base, model, key, opener)
        {"ok": result.lines, "warn": result.warnings, "refuse": result.refusals}[verdict].append(text)
    return result
