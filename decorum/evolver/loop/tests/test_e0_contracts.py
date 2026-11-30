"""Q-E0-1 to Q-E0-4: the Evolver side of the contract freeze (P2 07-test-plan.md, step E0).

Only the standard library, pyyaml and (test-only) jsonschema. No network, no key, no Docker.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import jsonschema
import pytest
import yaml

from conftest import CONTRACTS, EVOLVER, FIXTURES, LOOP_FIXTURES, REPO_ROOT

TRACE_SCHEMA = REPO_ROOT / "decorum/kernel/test/trace.schema.json"
P2_ARCH = REPO_ROOT / "docs/PRDs/phase-2-evolver/02-architecture.md"
TRIALS = ("trial-decisions", "trial-rule-error")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
EFFECT_COUNTS = ("refuse", "defer", "notify", "route")
TR4A_FIELDS = ("rule", "value", "hook", "effect", "task", "thread", "thread_type", "member", "reason")


def load(p: Path):
    return json.loads(p.read_text())


def v(schema: dict, ref: str | None = None) -> jsonschema.Draft202012Validator:
    jsonschema.Draft202012Validator.check_schema(schema)
    if ref:
        schema = {"$defs": schema["$defs"], "$ref": f"#/$defs/{ref}"}
    return jsonschema.Draft202012Validator(schema)


def fenced(md: Path, info: str) -> list[str]:
    return re.findall(r"^```" + re.escape(info) + r"[ \t]*\n(.*?)^```[ \t]*$", md.read_text(), flags=re.M | re.S)


def md_section(text: str, prefix: str, level: str = "##") -> str:
    m = re.search(r"^" + level + " " + re.escape(prefix) + r".*?(?=^" + level + r" |\Z)", text, flags=re.M | re.S)
    assert m, f"no section {level} {prefix}"
    return m.group(0)


def events(trial: str) -> list[dict]:
    text = (FIXTURES / trial / "agent/decorum/forum.jsonl").read_text()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def summary(trial: str) -> dict:
    return load(FIXTURES / trial / "agent/decorum/summary.json")


# ---------------------------------------------------------------------------------------------------- Q-E0-1


def test_q_e0_1_every_fixture_validates():
    """Every file under contracts/fixtures/ is either validated against its frozen schema or is a known
    non-contract file of a trial folder or of the version folder."""
    trace = load(TRACE_SCHEMA)
    event_v, summary_v = v(trace, "event"), v(trace, "summary")
    results_v = v(load(CONTRACTS / "results.schema.json"))
    check_v = v(load(CONTRACTS / "check-result.schema.json"))
    manifest_v = v(load(CONTRACTS / "manifest.schema.json"))
    lock_v = v(json.loads(fenced(CONTRACTS / "layouts.md", "json kernel-lock-schema")[0]))
    rulebook_v = v(json.loads(fenced(CONTRACTS / "layouts.md", "json rulebook-schema")[0]))

    seen = set()
    for p in sorted(x for x in FIXTURES.rglob("*") if x.is_file()):
        rel = p.relative_to(FIXTURES).as_posix()
        seen.add(rel)
        if rel.endswith("agent/decorum/forum.jsonl"):
            for line in p.read_text().splitlines():
                event_v.validate(json.loads(line))
        elif rel.endswith("agent/decorum/summary.json"):
            summary_v.validate(load(p))
        elif rel in ("results-complete.json", "results-incomplete.json"):
            results_v.validate(load(p))
        elif rel == "check-result.json":
            check_v.validate(load(p))
        elif rel == "kernel.lock":
            lock_v.validate(load(p))
        elif rel == "v900-fixture/manifest.json":
            manifest_v.validate(load(p))
        elif rel == "v900-fixture/rulebook.yaml":
            rulebook_v.validate(yaml.safe_load(p.read_text()))
        elif rel == "faux-rewards.example.json":
            assert isinstance(load(p), dict)
        elif re.fullmatch(r"trial-[a-z-]+/agent/decorum/sessions/[a-z0-9]+/[^/]+\.jsonl", rel):
            for line in p.read_text().splitlines():
                assert isinstance(json.loads(line), dict)
        elif re.fullmatch(r"trial-[a-z-]+/(result|config)\.json|trial-[a-z-]+/verifier/reward\.json"
                          r"|trial-[a-z-]+/agent/decorum/kernel_exit\.json", rel):
            assert isinstance(load(p), dict)
        elif re.fullmatch(r"trial-[a-z-]+/verifier/test-output\.txt|v900-fixture/(rules|playbook|team)/.+", rel):
            pass  # decoy verifier output; version-folder content (type-checked by Q-MC-1)
        else:
            pytest.fail(f"fixture file with no schema or known role: {rel}")
    for name in ("results-complete.json", "results-incomplete.json", "check-result.json", "kernel.lock",
                 "faux-rewards.example.json", "v900-fixture/manifest.json"):
        assert name in seen, name


# ---------------------------------------------------------------------------------------------------- Q-E0-2


def fold(evs: list[dict]) -> Counter:
    c: Counter = Counter()
    for e in evs:
        if e["kind"] in ("decision", "notification", "routing"):
            c[(e["rule"], e["hook"], e["effect"])] += 1
            if e["kind"] == "decision":
                for r in e["also_refused"]:
                    c[(r, e["hook"], "refuse")] += 1
                for r in e["also_deferred"]:
                    c[(r, e["hook"], "defer")] += 1
        elif e["kind"] == "rule_error":
            c[(e["rule"], e["hook"], "errors")] += 1
    return c


def test_q_e0_2_by_hook_equals_fold_and_fixture_holds_what_the_loop_needs():
    evs = events("trial-decisions")
    c = fold(evs)
    rules = summary("trial-decisions")["rules"]
    for key, r in rules.items():
        for hook, counts in r["by_hook"].items():
            for eff in (*EFFECT_COUNTS, "errors"):
                assert counts[eff] == c[(key, hook, eff)], f"{key}/{hook}/{eff}"
    for (key, hook, eff), n in c.items():
        assert rules[key]["by_hook"][hook][eff] == n
    for eff in EFFECT_COUNTS:
        assert sum(n for (_, _, e), n in c.items() if e == eff) >= 1, f"no {eff} in trial-decisions"
    # The double refusal: one decision, the second rule in also_refused, a count of 1 each (per handler return).
    double = [e for e in evs if e["kind"] == "decision" and e["also_refused"]]
    assert len(double) == 1
    d = double[0]
    for key in (d["rule"], *d["also_refused"]):
        assert rules[key]["by_hook"][d["hook"]]["refuse"] == 1
    # Every rule-decision event carries the TR-4a fields.
    for t in TRIALS:
        for e in events(t):
            if e["kind"] in ("decision", "notification", "routing"):
                missing = [f for f in TR4A_FIELDS if f not in e]
                assert not missing, f"{t} seq {e['seq']}: {missing}"


def test_q_e0_2_sessions_validity_and_verifier():
    for t in TRIALS:
        sessions = FIXTURES / t / "agent/decorum/sessions"
        agents = [p for p in sessions.iterdir() if p.is_dir()]
        assert {"manager"} <= {p.name for p in agents} and len(agents) >= 2
        for a in agents:
            assert len(list(a.glob("*.jsonl"))) == 1 and len(list(a.iterdir())) == 1, f"{t}: {a.name}"
        assert (FIXTURES / t / "verifier").is_dir()
    ok, bad = summary("trial-decisions"), summary("trial-rule-error")
    assert (ok["rule_errors"], ok["validity"], ok["valid"]) == (0, "valid", True)
    assert (bad["rule_errors"], bad["validity"], bad["valid"]) == (1, "rule_invalid", False)
    assert sum(1 for e in events("trial-rule-error") if e["kind"] == "rule_error") == 1
    assert (FIXTURES / "trial-decisions/verifier/test-output.txt").is_file()


# ---------------------------------------------------------------------------------------------------- Q-E0-3


def cli_text() -> str:
    return (CONTRACTS / "cli.md").read_text()


def cli_flags(title: str) -> set[str]:
    return set(re.findall(r"^\| `(--[a-z][a-z0-9-]*)` \|", md_section(cli_text(), title), flags=re.M))


def calls_in_p2(section_prefix: str, command: str) -> set[str]:
    """Every flag passed to `command` in the code of a section of P2 02 (inline code and fenced blocks)."""
    text = md_section(P2_ARCH.read_text(), section_prefix, "###")
    flags: set[str] = set()
    snippets = re.findall(r"```\n(.*?)```", text, flags=re.S) + re.findall(r"`([^`\n]+)`", text)
    for snip in snippets:
        if command in snip:
            flags |= set(re.findall(r"(?<![\w-])--[a-z][a-z0-9-]*", snip.split(command, 1)[1]))
    common = re.search(r"Common flags on every call: `([^`]+)`", text.replace("\n", " "))
    if common and command == "evaluate.sh":
        flags |= set(re.findall(r"--[a-z][a-z0-9-]*", common.group(1)))
    return flags


def test_q_e0_3_cli_covers_every_call_the_loop_makes():
    nv, gate, ev = cli_flags("2."), cli_flags("3."), cli_flags("5.")
    want_nv = calls_in_p2("6.1", "new_version.sh")
    want_gate = calls_in_p2("6.2", "check.sh")
    want_ev = calls_in_p2("6.3", "evaluate.sh") | calls_in_p2("6.6", "evaluate.sh")
    assert "--dest" in want_nv and want_nv <= nv, sorted(want_nv - nv)
    assert "--workspace" in want_gate and want_gate <= gate, sorted(want_gate - gate)
    assert want_ev and want_ev <= ev, sorted(want_ev - ev)
    assert {"--dry-run", "--rule-mode", "--resume", "--tasks", "--allow-unlocked"} <= ev


def test_q_e0_3_exit_codes_launcher_and_status():
    text = cli_text()
    nv = md_section(text, "2.")
    assert re.findall(r"^\| `(\d)` \|", nv, flags=re.M) == ["0", "1", "2"]
    things = re.findall(r"^\| `([a-z ]+)` \| `", md_section(text, "7."), flags=re.M)
    assert things == ["version", "task list", "task concurrency", "rule mode", "dry run", "job folder"]
    status = load(CONTRACTS / "check-result.schema.json")
    assert "pass" in json.dumps(status) and sorted(_enum_of(status, "status")) == ["fail", "pass", "skip"]
    assert {r["status"] for r in load(FIXTURES / "check-result.json")} == {"pass", "fail", "skip"}


def _enum_of(schema, prop: str) -> list:
    found = []

    def walk(x):
        if isinstance(x, dict):
            if prop in x.get("properties", {}) and "enum" in x["properties"][prop]:
                found.extend(x["properties"][prop]["enum"])
            for y in x.values():
                walk(y)
        elif isinstance(x, list):
            for y in x:
                walk(y)

    walk(schema)
    return sorted(set(found))


def test_q_e0_3_faux_rewards_file_has_each_entry_kind():
    data = load(FIXTURES / "faux-rewards.example.json")
    kinds = set()
    for key, tasks in data.items():
        assert key == "*" or HEX64.match(key), key
        for task, entries in tasks.items():
            assert isinstance(entries, list) and entries, task
            for e in entries:
                if isinstance(e, dict):
                    assert e.get("reward") in (0, 1)
                    for a in e.get("activation", []):
                        assert set(a) == {"rule", "hook", "effect", "count"}
                    kinds.add("object")
                else:
                    assert e in (0, 1, "rule_error", "infra_error", "infra_error_once"), e
                    kinds.add(json.dumps(e))
    assert kinds == {"0", "1", '"rule_error"', '"infra_error"', '"infra_error_once"', "object"}
    assert "*" in data and any(HEX64.match(k) for k in data)


# ---------------------------------------------------------------------------------------------------- Q-E0-4


LOCKED = ["decorum/kernel", "decorum/prompts", "decorum/evolver/contracts", "decorum/evolver/check.sh",
          "decorum/evolver/new_version.sh", "decorum/evolver/lock_kernel.sh", "decorum/evolver/generate.sh"]


def test_q_e0_4_kernel_lock_format():
    lock = load(FIXTURES / "kernel.lock")
    assert list(lock) == ["schema_version", "api_version", "kernel_sha256", "commit", "locked_at", "paths"]
    assert lock["schema_version"] == 1 and lock["api_version"] == 1
    assert HEX64.match(lock["kernel_sha256"]) and re.fullmatch(r"[0-9a-f]{40}", lock["commit"])
    assert sorted(lock["paths"]) == sorted(LOCKED) and all(HEX64.match(h) for h in lock["paths"].values())


def test_q_e0_4_hook_effects_tables_are_equal():
    contract = load(CONTRACTS / "hook-effects.json")
    loop = load(EVOLVER / "loop/hook_effects.json")
    assert loop == contract
    assert len(contract["hooks"]) == 20


def resolve_task(dataset: dict, task_id: str, swepro_dir: Path) -> tuple[str, dict]:
    """The rule of layouts.md section 7: text from <task root>/<id>/instruction.md, metadata from task_meta."""
    assert dataset["benchmark"] == "swebenchpro"
    folder = swepro_dir / "v2" / "tasks" / task_id
    text = (folder / "instruction.md").read_text(encoding="utf-8")
    lines = text.split("\n")
    canary = re.compile(r"^(<!--.*canary.*-->|#.*canary.*)$", re.I)
    i = 0
    while i < len(lines) and canary.match(lines[i].strip()):
        i += 1
    if i:
        while i < len(lines) and not lines[i].strip():
            i += 1
        text = "\n".join(lines[i:])
    return text, dataset["task_meta"][task_id]


@pytest.mark.parametrize("name", ["fixture-2", "fixture-20"])
def test_q_e0_4_dataset_files_resolve(name: str):
    ds = load(LOOP_FIXTURES / "datasets" / f"{name}.json")
    v(json.loads(fenced(CONTRACTS / "layouts.md", "json dataset-schema")[0])).validate(ds)
    h = hashlib.sha256("\n".join([ds["benchmark"], *ds["tasks"]]).encode()).hexdigest()[:12]
    assert ds["hash"] == h
    for task in ds["tasks"]:
        text, meta = resolve_task(ds, task, LOOP_FIXTURES / "swebench-pro")
        assert text.strip()
        assert meta["repo"] and meta["language"] and isinstance(meta["patch_lines"], int)
    if name == "fixture-2":
        ref = f"{ds['name']}@{ds['hash']}"
        assert load(FIXTURES / "results-complete.json")["dataset"] == ref


def test_q_e0_4_hash_outputs_and_places():
    for cmd in ("hash kernel", "hash version", "hash tree"):
        (block,) = fenced(CONTRACTS / "cli.md", f"output {cmd}")
        lines = [line for line in block.splitlines() if line.strip()]
        assert len(lines) == 1 and HEX64.match(lines[0]), cmd
    layouts = (CONTRACTS / "layouts.md").read_text()
    places = md_section(layouts, "9.4", "###")
    order = [m for m in re.findall(r"`(regrade/reward\.json|verifier/reward\.json|result\.json)`", places)]
    assert order[:3] == ["regrade/reward.json", "verifier/reward.json", "result.json"]
    reward = load(FIXTURES / "trial-decisions/verifier/reward.json")
    assert reward["reward"] in (0, 1)
    assert "$JOBS_DIR/$JOB_NAME" in cli_text()
