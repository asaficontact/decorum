"""`loop/credits.py`: the credit and key check of an explore run, before its paid steps (`loop/explore.py`).

One tiny request per distinct (provider, key) the run uses (its trial models, `trials.manager_model` and
`trials.worker_model`, unless the backend is `fake`; its proposer model, `proposer.model` on `proposer.key_env`, unless
the proposer is `fake`):

    openai      POST https://api.openai.com/v1/responses  {"model": m, "input": "ping", "max_output_tokens": 16}
    moonshotai  POST https://api.moonshot.ai/v1/chat/completions  {"model": m, "messages": [...], "max_tokens": 1}

Other providers are skipped with a note (no endpoint is guessed). A request costs a few tokens: well under a cent.

The key is read by name as the loop reads it (`proposer.build_env`): the environment, else the trial environment
file (`$ENV_FILE`, else `<tree>/base_forum/.env`). It is sent only in the request's `Authorization` header and never
printed or logged; an error message the API returns is printed with anything that looks like a key masked.

The answer of each request:

- HTTP 2xx: ok.
- HTTP 401 or 403 (the key is refused), 402, or a 4xx whose error says the account has no credits or quota left
  (OpenAI's `insufficient_quota`, Moonshot's `exceeded_current_quota_error`, a message about credits, billing or the
  balance): a refusal. The caller stops before anything is spent (exit 2).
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
    else:
        trials = cfg.get("trials") or {}
        defaults = proposer_lib.TRIAL_MODEL_DEFAULTS
        for key, setting in (("manager_model", "AUTHORITY_MODEL"), ("worker_model", "WORKER_MODEL")):
            model = trials.get(key) or environ.get(setting) or defaults[setting]
            provider, _, name = model.partition("/")
            key_env = proposer_lib.PROVIDER_KEYS.get(provider)
            if key_env is None or provider not in PROVIDER_NAMES:
                notes.append(f"{model} not checked: no credit check is known for provider {provider!r}")
                continue
            uses = found.setdefault((provider, key_env), [])
            if name not in uses:
                uses.append(name)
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


def read_key(name: str, env_file: Path, environ: Mapping[str, str]) -> str:
    """The key by name, as the loop reads the proposer key: the environment, else the env file (never passed on)."""
    if environ.get(name):
        return environ[name]
    try:
        return proposer_lib._read_env_file(env_file).get(name, "")
    except proposer_lib.EnvironmentRefused:
        return ""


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
    return result
