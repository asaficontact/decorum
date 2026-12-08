"""The settings of an explore run that can change while it runs (`host/explore/settings.json`).

A run's `config.yaml` is frozen at init (02 section 5.1), so the round settings the owner may change between
rounds of an explore run (`run.kind: explore`) live in this small record instead:

- `full_attempts` (N, default 1): the child's full pass runs every task N times (`evaluate.sh --attempts N`); its
  score on a task is its pass rate over those attempts;
- `canary` (default true): false skips the canary state (stage 0 goes straight to the full pass);
- `proposer_service_tier` (default none: `proposer.service_tier` of the config): the OpenAI service tier of the
  Codex proposer's sessions, `flex` or `standard` (`proposer.with_service_tier`, which also rescales the session's
  prices). Added for the all-Luna run of 2026-12-07, whose flex proposer sessions failed on "Flex capacity
  unavailable".

`loop/explore.py` writes it (`evolve-start.sh --full-attempts N --no-canary`, `evolve-continue.sh --full-attempts N`,
`--no-canary`, `--canary`, `--proposer-service-tier T`); `evolve.py` reads it for explore runs only, when a round
starts, and copies the values in force into the new candidate's `meta.explore`. Every later state of that round
reads `meta.explore`, so a resumed round keeps the values it started with, and a change applies to the rounds started
after it. A run without the file (or a candidate without `meta.explore`) has the defaults. Main and setup runs never
read it.
"""

from __future__ import annotations

from pathlib import Path

from loop.archive import read_json, utc_now, write_json_atomic

PATH = ("host", "explore", "settings.json")
DEFAULTS = {"full_attempts": 1, "canary": True}
OPTIONAL = ("proposer_service_tier",)  # present only once set; absent: the config's value
KEYS = tuple(DEFAULTS) + OPTIONAL
PROPOSER_TIERS = ("flex", "standard")  # standard: no service tier in the request (the account's default tier)


def path(run_dir: Path) -> Path:
    return Path(run_dir).joinpath(*PATH)


def _clean(values: dict) -> dict:
    """The settings of `values` over the defaults; a value of the wrong type is a refusal."""
    out = dict(DEFAULTS)
    for key in KEYS:
        if key in values and values[key] is not None:
            out[key] = values[key]
    n = out["full_attempts"]
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError(f"full_attempts must be a whole number 1 or more, not {n!r}")
    if not isinstance(out["canary"], bool):
        raise ValueError(f"canary must be true or false, not {out['canary']!r}")
    tier = out.get("proposer_service_tier")
    if tier is not None and tier not in PROPOSER_TIERS:
        raise ValueError(f"proposer_service_tier must be one of {', '.join(PROPOSER_TIERS)}, not {tier!r}")
    return out


def read(run_dir: Path) -> dict:
    """The settings in force: `{full_attempts, canary}` and `proposer_service_tier` once set (the defaults when the
    run has no record)."""
    p = path(run_dir)
    return _clean(read_json(p)) if p.is_file() else dict(DEFAULTS)


def write(run_dir: Path, *, reason: str, **changes) -> dict:
    """Set the given settings (None: unchanged) for the rounds started from now on and return those in force. Each
    write that changes something appends `{at, reason, full_attempts, canary}` (and `proposer_service_tier` once
    set) to `history`."""
    p = path(run_dir)
    record = read_json(p) if p.is_file() else {"history": []}
    before = _clean(record)
    after = _clean({**before, **{k: v for k, v in changes.items() if k in KEYS and v is not None}})
    if after != before or not p.is_file():
        history = list(record.get("history") or [])
        history.append({"at": utc_now(), "reason": reason, **after})
        p.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(p, {"schema_version": 1, **after, "history": history})
    return after


def of_meta(meta: dict) -> dict:
    """The settings a candidate's round started with (`meta.explore`), the defaults when it has none (a main or
    setup run's candidate, or one of an explore run made before this record existed)."""
    return _clean(meta.get("explore") or {})


def describe(settings: dict) -> str:
    """One phrase for the terminal and the reports: `full pass 2 attempts per task, canary off`."""
    n = settings["full_attempts"]
    text = f"full pass {n} attempt{'s' if n != 1 else ''} per task, canary {'on' if settings['canary'] else 'off'}"
    tier = settings.get("proposer_service_tier")
    return text + (f", proposer tier {tier}" if tier else "")
