"""Q-MC-1: the contract freeze (P1 06-test-plan.md, milestone MC; WC.1 to WC.7).

Run by `base_forum/scripts/test_all.sh contracts` (pytest, jsonschema, pyyaml; TypeScript from
DECORUM_NODE_MODULES or the kernel package's node_modules). No network, no key, no Docker. The tag signatures of
both leads are a review step, not a test.

This folder is hash-locked, the planning documents are not: so this file never reads docs/. The expected sets
below were copied from the documents at the freeze (P1 03 section 2.2 as amended by the owner's decision; P1 07
E-5, E-6, E-15) and change only with the contracts, by the procedure of contracts/CHANGELOG.md.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import jsonschema
import pytest
import yaml

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE.parent
ROOT = CONTRACTS.parents[2]
KERNEL_SRC = ROOT / "decorum" / "kernel" / "src"
TRACE_SCHEMA = ROOT / "decorum" / "kernel" / "test" / "trace.schema.json"
FIX = CONTRACTS / "fixtures"

sys.path.insert(0, str(HERE))
import reference_hash  # noqa: E402

LOCKED_PATHS = [
    "decorum/kernel",
    "decorum/prompts",
    "decorum/evolver/contracts",
    "decorum/evolver/check.sh",
    "decorum/evolver/new_version.sh",
    "decorum/evolver/lock_kernel.sh",
    "decorum/evolver/generate.sh",
]
M1_HOOKS = {"thread.read", "thread.post", "task.close", "tool.call", "member.spawn", "member.resume", "trial.end"}
EFFECTS = ["allow", "refuse", "defer", "notify", "route"]
# P1 03 section 2.2, the "Effects accepted" column (owner's decision at the freeze: notify on every hook but message.route).
HOOK_TABLE = {
    "trial.start": ["notify"],
    "trial.end": ["allow", "refuse", "notify"],
    "plan.submit": ["allow", "refuse", "notify"],
    "plan.amend": ["allow", "refuse", "defer", "notify"],
    "task.assign": ["allow", "refuse", "defer", "notify"],
    "task.start": ["allow", "refuse", "notify"],
    "task.close": ["allow", "refuse", "defer", "notify"],
    "member.spawn": ["allow", "refuse", "notify"],
    "member.resume": ["allow", "refuse", "notify"],
    "member.idle": ["notify"],
    "thread.create": ["allow", "refuse", "defer", "notify"],
    "thread.join": ["allow", "refuse", "defer", "notify"],
    "thread.read": ["allow", "refuse", "notify"],
    "thread.post": ["allow", "refuse", "notify"],
    "thread.close": ["allow", "refuse", "notify"],
    "message.route": ["route"],
    "tool.call": ["allow", "refuse", "notify"],
    "tool.result": ["notify"],
    "usage.update": ["notify"],
    "clock.tick": ["notify"],
}
# The flags of the usage lines of P1 07 E-5, E-6 and E-15.
DOC_FLAGS = {
    "new_version.sh": {"--dest"},
    "check.sh": {"--real-smoke", "--out", "--workspace"},
    "evaluate.sh": {"--attempts", "--tasks", "--mode", "--backend", "--rule-mode", "--concurrency", "--max-cost-usd",
                    "--abort-after-invalid", "--retry-infra", "--resume", "--out", "--no-manifest-write",
                    "--allow-unlocked", "--dry-run"},
}
INFRA_REASONS = ["no_summary", "kernel_crash", "config_error", "model_api", "signal", "sandbox", "no_grade"]
TRIALS = ["trial-decisions", "trial-rule-error"]
HEX64 = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------------------------------- helpers


def load_json(p: Path):
    return json.loads(p.read_text())


def validator(schema: dict, ref: str | None = None) -> jsonschema.Draft202012Validator:
    jsonschema.Draft202012Validator.check_schema(schema)
    if ref:
        schema = {"$schema": schema.get("$schema"), "$defs": schema["$defs"], "$ref": f"#/$defs/{ref}"}
    return jsonschema.Draft202012Validator(schema)


def fenced(md: Path, info: str) -> list[str]:
    """Bodies of the fenced blocks of `md` whose info string is exactly `info`."""
    text = md.read_text()
    return re.findall(r"^```" + re.escape(info) + r"[ \t]*\n(.*?)^```[ \t]*$", text, flags=re.M | re.S)


def section(md_text: str, heading_prefix: str) -> str:
    """Text of the `## ` section whose heading starts with `heading_prefix`, up to the next `## `."""
    m = re.search(r"^## " + re.escape(heading_prefix) + r".*?(?=^## |\Z)", md_text, flags=re.M | re.S)
    assert m, f"no section '## {heading_prefix}'"
    return m.group(0)


def flags_in(text: str) -> set[str]:
    return set(re.findall(r"^\| `(--[a-z][a-z0-9-]*)` \|", text, flags=re.M))


def api_text() -> str:
    return (KERNEL_SRC / "api.ts").read_text()


def api_hooks() -> list[str]:
    m = re.search(r"export const HOOKS = \[(.*?)\] as const", api_text(), flags=re.S)
    assert m, "api.ts exports no HOOKS array"
    return re.findall(r'"([a-z.]+)"', m.group(1))


def api_interface(name: str) -> dict[str, str]:
    m = re.search(r"export interface " + name + r" \{(.*?)^\}", api_text(), flags=re.S | re.M)
    assert m, f"api.ts has no interface {name}"
    return dict(re.findall(r'^\s*"([a-z.]+)":\s*([^;]+);', m.group(1), flags=re.M))


def node_modules() -> Path:
    candidates = [os.environ.get("DECORUM_NODE_MODULES"), ROOT / "decorum/kernel/node_modules",
                  ROOT / "base_forum/runtime/node_modules"]
    for c in candidates:
        if c and (Path(c) / ".bin" / "tsc").exists():
            return Path(c)
    pytest.fail("no TypeScript compiler: set DECORUM_NODE_MODULES or run npm ci in the kernel package")


def gate_tsc_options() -> list[str]:
    """The compiler options of gate step 5, read from cli.md (so the test and the contract cannot drift)."""
    row = next(l for l in (CONTRACTS / "cli.md").read_text().splitlines() if l.startswith("| 5 | type check |"))
    m = re.search(r"`(--strict[^`]*)`", row)
    assert m, "cli.md step 5 names no compiler options"
    return m.group(1).split()


def tsc(tree: Path, files: list[str]) -> subprocess.CompletedProcess:
    nm = node_modules()
    opts = gate_tsc_options()
    if "--types" in opts:
        opts += ["--typeRoots", str(nm / "@types")]
    return subprocess.run([str(nm / ".bin" / "tsc"), *opts, *files], cwd=tree, capture_output=True, text=True)


@pytest.fixture
def ts_tree(tmp_path: Path) -> Path:
    """decorum/kernel/src (api.ts, testing.ts), decorum/versions/v900-fixture and the probe, laid out as in a checkout."""
    t = tmp_path / "tree"
    shutil.copytree(KERNEL_SRC, t / "decorum/kernel/src", ignore=shutil.ignore_patterns("*.js"))
    shutil.copytree(FIX / "v900-fixture", t / "decorum/versions/v900-fixture")
    (t / "decorum/evolver/contracts/tests").mkdir(parents=True)
    shutil.copy(HERE / "state_view_probe.ts", t / "decorum/evolver/contracts/tests/state_view_probe.ts")
    return t


def forum_events(trial: str) -> list[dict]:
    return [json.loads(l) for l in (FIX / trial / "agent/decorum/forum.jsonl").read_text().splitlines() if l.strip()]


def summary(trial: str) -> dict:
    return load_json(FIX / trial / "agent/decorum/summary.json")


def fold(events: list[dict]) -> Counter:
    """TR-5 fold: (rule, hook, effect) counts from the rule-decision events, also_refused and also_deferred included."""
    c: Counter = Counter()
    for e in events:
        if e["kind"] in ("decision", "notification", "routing"):
            c[(e["rule"], e["hook"], e["effect"])] += 1
            if e["kind"] == "decision":
                for r in e.get("also_refused") or []:
                    c[(r, e["hook"], "refuse")] += 1
                for r in e.get("also_deferred") or []:
                    c[(r, e["hook"], "defer")] += 1
        elif e["kind"] == "rule_error":
            c[(e["rule"], e["hook"], "errors")] += 1
    return c


# ---------------------------------------------------------------------------------- every fixture validates


def test_trace_fixtures_validate():
    schema = load_json(TRACE_SCHEMA)
    ev, sm = validator(schema, "event"), validator(schema, "summary")
    for t in TRIALS:
        events = forum_events(t)
        assert events[0]["kind"] == "trial_started" and events[0]["schema"] == 2 and events[0]["seq"] == 1
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1)), f"{t}: seq not contiguous"
        for e in events:
            ev.validate(e)
        sm.validate(summary(t))


def test_trace_schema_rejects_bad_records():
    schema = load_json(TRACE_SCHEMA)
    sm, ev = validator(schema, "summary"), validator(schema, "event")
    s = summary("trial-decisions")
    for bad in ({**s, "rule_modes": []}, {**s, "validity": "ok"}, {**s, "infra_reason": "no_grade"}):
        assert not sm.is_valid(bad)
    decision = next(e for e in forum_events("trial-decisions") if e["kind"] == "decision")
    assert not ev.is_valid({**decision, "kind": "refusal"})
    assert not ev.is_valid({**decision, "hook": "no.such_hook"})
    note = next(e for e in forum_events("trial-decisions") if e["kind"] == "notification") if any(
        e["kind"] == "notification" for e in forum_events("trial-decisions")) else None
    assert note is not None
    assert not ev.is_valid({**note, "hook": "message.route"}), "notify is not accepted on message.route"


def test_comparison_mode_validity_fields():
    v = validator(load_json(TRACE_SCHEMA), "comparison_summary_validity")
    assert v.is_valid({"valid": True, "validity": "valid", "infra_reason": None})
    assert v.is_valid({"valid": False, "validity": "infra_invalid", "infra_reason": "signal"})
    assert not v.is_valid({"valid": False, "validity": "rule_invalid", "infra_reason": None})


def test_results_fixtures_validate():
    v = validator(load_json(CONTRACTS / "results.schema.json"))
    for name in ("results-complete.json", "results-incomplete.json"):
        v.validate(load_json(FIX / name))


def test_check_result_fixture_validates():
    v = validator(load_json(CONTRACTS / "check-result.schema.json"))
    records = load_json(FIX / "check-result.json")
    v.validate(records)
    assert {r["status"] for r in records} == {"pass", "fail", "skip"}


def test_v900_fixture_is_a_version_folder():
    d = FIX / "v900-fixture"
    assert sorted(p.name for p in d.iterdir()) == ["manifest.json", "playbook", "rulebook.yaml", "rules", "team"]
    validator(load_json(CONTRACTS / "manifest.schema.json")).validate(load_json(d / "manifest.json"))
    rb_schema = json.loads(fenced(CONTRACTS / "layouts.md", "json rulebook-schema")[0])
    validator(rb_schema).validate(yaml.safe_load((d / "rulebook.yaml").read_text()))
    rules = sorted(p.name for p in (d / "rules").iterdir())
    keys = sorted(n[:-3] for n in rules if not n.endswith(".test.ts"))
    assert rules == sorted([f"{k}.ts" for k in keys] + [f"{k}.test.ts" for k in keys])
    for k in keys:
        src = (d / "rules" / f"{k}.ts").read_text()
        assert f'key: "{k}"' in src, f"{k}.ts: key differs from the file name"
        assert re.search(r"^import type \{[^}]*\} from \"\.\./\.\./\.\./kernel/src/api\.ts\";", src, flags=re.M)
        assert src.rstrip().endswith("export default rule;")


def test_kernel_lock_fixture():
    lock = load_json(FIX / "kernel.lock")
    validator(json.loads(fenced(CONTRACTS / "layouts.md", "json kernel-lock-schema")[0])).validate(lock)
    assert list(lock) == ["schema_version", "api_version", "kernel_sha256", "commit", "locked_at", "paths"]
    assert sorted(lock["paths"]) == sorted(LOCKED_PATHS)
    assert all(HEX64.match(h) for h in [lock["kernel_sha256"], *lock["paths"].values()])
    assert re.fullmatch(r"[0-9a-f]{40}", lock["commit"])


def test_faux_rewards_example_parses():
    data = load_json(FIX / "faux-rewards.example.json")
    kinds = set()
    for key, tasks in data.items():
        assert key == "*" or HEX64.match(key)
        for entries in tasks.values():
            for e in entries:
                kinds.add(json.dumps(e, sort_keys=True) if not isinstance(e, dict) else "object")
    assert {"1", "0", '"rule_error"', '"infra_error"', '"infra_error_once"', "object"} <= kinds


def test_fixture_hashes_are_consistent():
    """The fixtures carry the v900 hash, the fixture kernel hash and the fixture dataset ref."""
    v900 = reference_hash.hash_version(FIX / "v900-fixture")
    kernel = load_json(FIX / "kernel.lock")["kernel_sha256"]
    assert load_json(FIX / "v900-fixture/manifest.json")["kernel_sha256"] == kernel
    for t in TRIALS:
        s = summary(t)
        assert s["version"]["name"] == "v900-fixture" and s["version"]["sha256"] == v900
        assert s["kernel"]["sha256"] == kernel
        assert forum_events(t)[0]["version"]["sha256"] == v900
        rb = yaml.safe_load((FIX / "v900-fixture/rulebook.yaml").read_text())
        assert s["rulebook"] == rb and forum_events(t)[0]["rulebook"] == rb
    for name in ("results-complete.json", "results-incomplete.json"):
        r = load_json(FIX / name)
        assert (r["version_sha256"], r["kernel_sha256"]) == (v900, kernel)


# ---------------------------------------------------------------------------------------------- api.ts


def test_api_ts_compiles_with_v900_rules_and_probe(ts_tree: Path):
    files = ["decorum/kernel/src/api.ts", "decorum/kernel/src/testing.ts",
             "decorum/evolver/contracts/tests/state_view_probe.ts",
             *sorted(str(p.relative_to(ts_tree)) for p in (ts_tree / "decorum/versions/v900-fixture/rules").glob("*.ts"))]
    r = tsc(ts_tree, files)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("hook,bad", [("tool.call", "defer"), ("task.close", "route"), ("message.route", "notify")])
def test_api_ts_rejects_effects_a_hook_does_not_accept(ts_tree: Path, hook: str, bad: str):
    call = {"defer": 'defer("manager")', "route": "route({ deliver: [], queue: [] })", "notify": 'notify(["manager"], "x")'}[bad]
    src = f"""import type {{ RuleFactory }} from "../../../kernel/src/api.ts";
const rule: RuleFactory = ({{ allow, refuse, defer, notify, route }}) => ({{
  key: "probe.bad", scope: ["forum"], enforcement: "prevented",
  value: {{ kind: "enum", values: ["off"] }}, default: "off", describe: {{ off: "Probe." }},
  on: {{ "{hook}": () => {call} }},
}});
export default rule;
"""
    p = ts_tree / "decorum/versions/v900-fixture/rules/probe.bad.ts"
    p.write_text(src)
    r = tsc(ts_tree, ["decorum/kernel/src/api.ts", str(p.relative_to(ts_tree))])
    assert r.returncode != 0, f"{bad} on {hook} type-checked"


def test_api_ts_declares_20_hooks_with_events_and_no_outcome():
    text = api_text()
    assert re.search(r"^export const API_VERSION = 1;", text, flags=re.M)
    hooks = api_hooks()
    assert len(hooks) == 20 and len(set(hooks)) == 20
    assert set(hooks) == set(HOOK_TABLE), "api.ts hooks differ from the hook table (P1 03 section 2.2)"
    assert set(api_interface("HookEvents")) == set(hooks)
    assert not re.search(r"\boutcome\b", text), "state.decisions[] has `effect`, never `outcome` (S-9)"


def test_hook_effects_json_matches_api_and_table():
    data = load_json(CONTRACTS / "hook-effects.json")
    table = data["hooks"]
    assert set(table) == set(api_hooks()) and len(table) == 20
    accepts = {h: [e for e in EFFECTS if f'"{e}"' in v] for h, v in api_interface("HookAccepts").items()}
    doc = HOOK_TABLE
    for h, effs in table.items():
        assert effs == [e for e in EFFECTS if e in effs], f"{h}: effects not in canonical order"
        assert effs == accepts[h], f"{h}: hook-effects.json {effs} != api.ts {accepts[h]}"
        assert effs == doc[h], f"{h}: hook-effects.json {effs} != P1 03 table {doc[h]}"
    assert table["message.route"] == ["route"]
    assert all("notify" in e for h, e in table.items() if h != "message.route")


def test_hook_status_has_one_row_per_hook():
    rows = re.findall(r"^\| H-\d+ \| `([a-z.]+)` \| ([^|]+?) \|$", (CONTRACTS / "hook-status.md").read_text(), flags=re.M)
    assert sorted(h for h, _ in rows) == sorted(api_hooks())
    for h, status in rows:
        # From M4 on (W4.13, Q-M4-13) no hook stays "declared": the 13 later hooks then read "raised from M4".
        allowed = {"raised from M1"} if h in M1_HOOKS else {"declared, raised from M4", "raised from M4"}
        assert status in allowed, f"{h}: {status}"


# --------------------------------------------------------------------------------------------------- cli.md


def test_cli_lists_every_flag_of_e5_e6_e15():
    cli = (CONTRACTS / "cli.md").read_text()
    for command, title in (("new_version.sh", "2."), ("check.sh", "3."), ("evaluate.sh", "5.")):
        want = DOC_FLAGS[command]
        have = flags_in(section(cli, title))
        assert want and want <= have, f"{command}: missing {sorted(want - have)}"
    ev = flags_in(section(cli, "5."))
    assert {"--rule-mode", "--allow-unlocked", "--dry-run"} <= ev
    assert "--workspace" in flags_in(section(cli, "3."))


def test_cli_statements():
    cli = (CONTRACTS / "cli.md").read_text()
    nv = section(cli, "2.")
    for code in ("0", "1", "2"):
        assert re.search(r"^\| `" + code + r"` \|", nv, flags=re.M), f"new_version.sh exit {code}"
    ev = section(cli, "5.")
    assert re.search(r"`<dataset>`[^\n]*file path", ev), "cli.md must say <dataset> is a dataset file path"
    gate = section(cli, "3.")
    assert "$TMPDIR" in gate and "--out" in gate and "GIT_OPTIONAL_LOCKS=0" in gate
    assert re.search(r"no git lock", gate)
    assert re.search(r"outside `decorum/versions/`", gate)
    assert re.search(r"sibling", gate), "the rule that finds the parent of a folder outside decorum/versions/"
    for cmd in ("hash kernel", "hash version", "hash tree"):
        blocks = fenced(CONTRACTS / "cli.md", f"output {cmd}")
        assert len(blocks) == 1, cmd
        lines = [l for l in blocks[0].splitlines() if l.strip()]
        assert len(lines) == 1 and HEX64.match(lines[0]), f"{cmd}: one line of 64 lowercase hex"
    launcher = section(cli, "7.")
    things = re.findall(r"^\| `([a-z ]+)` \| `", launcher, flags=re.M)
    assert things == ["version", "task list", "task concurrency", "rule mode", "dry run", "job folder"]


def test_check_result_schema_open_step_closed_status():
    v = validator(load_json(CONTRACTS / "check-result.schema.json"))
    rec = {"step": "a_step_nobody_knows", "status": "pass", "code": None, "message": None, "file": None,
           "line": None, "key": None, "seconds": 0.1}
    assert v.is_valid([rec])
    for status in ("ok", "skipped", "PASS"):
        assert not v.is_valid([{**rec, "status": status}])


def test_results_schema_requirements():
    v = validator(load_json(CONTRACTS / "results.schema.json"))
    base = load_json(FIX / "results-complete.json")
    assert v.is_valid(base)
    for key in ("models", "thinking", "rule_modes"):
        assert not v.is_valid({k: x for k, x in base.items() if k != key}), f"{key} must be required"
    assert not v.is_valid({**base, "rule_modes": []})
    trial = next(t for a in base["attempts"] for t in a["trials"] if t["outcome"] == "infra_error")
    for reason in INFRA_REASONS:
        doc = {**base, "attempts": [{**base["attempts"][0], "trials": [{**trial, "infra_reason": reason}]}]}
        assert v.is_valid(doc), f"infra_reason {reason} must be accepted"
    bad = {**trial, "infra_reason": "network"}
    assert not v.is_valid({**base, "attempts": [{**base["attempts"][0], "trials": [bad]}]})


# ---------------------------------------------------------------------------------------------- layouts.md


def test_layouts_holds_every_frozen_item():
    text = (CONTRACTS / "layouts.md").read_text()
    for needle in ("rulebook.yaml", "rules/", "playbook/", "team/", "manifest.json",  # V-1 list
                   "v[0-9]{3}-[a-z0-9-]+", "c-[a-z0-9-]+",  # name patterns
                   "task_meta", "instruction.md",  # dataset format, task text
                   "agent/decorum/", "summary.json", "forum.jsonl", "sessions/<agent>/",  # trial folder
                   "regrade/reward.json", "verifier/reward.json", "verifier_result.rewards.reward",  # reward places
                   "config.json", "kernel.lock"):
        assert needle in text, needle
    for info in ("json rulebook-schema", "json kernel-lock-schema", "json dataset-schema", "json hash-vectors"):
        assert len(fenced(CONTRACTS / "layouts.md", info)) == 1, info


def test_hash_vectors_reproduce():
    assert reference_hash.main(["selftest"]) == 0


# ----------------------------------------------------------------------------------- trial-decisions content


def test_double_refusal_and_fold():
    events = forum_events("trial-decisions")
    doubles = [e for e in events if e["kind"] == "decision" and e["also_refused"]]
    assert len(doubles) == 1
    d = doubles[0]
    assert d["effect"] == "refuse" and len(d["also_refused"]) == 1
    second = d["also_refused"][0]
    by_hook = summary("trial-decisions")["rules"]
    assert by_hook[d["rule"]]["by_hook"][d["hook"]]["refuse"] == 1
    assert by_hook[second]["by_hook"][d["hook"]]["refuse"] == 1
    for t in TRIALS:
        c = fold(forum_events(t))
        rules = summary(t)["rules"]
        for key, r in rules.items():
            for hook, counts in r["by_hook"].items():
                for eff in ("refuse", "defer", "notify", "route", "errors"):
                    assert counts[eff] == c[(key, hook, eff)], f"{t}: {key}/{hook}/{eff}"
                assert counts["evaluations"] >= counts["allow"] + counts["refuse"] + counts["defer"] + counts["route"] - counts["errors"]
        assert summary(t)["rule_errors"] == sum(v for k, v in c.items() if k[2] == "errors")
    c = fold(events)
    for eff in ("refuse", "defer", "notify", "route"):
        assert sum(v for k, v in c.items() if k[2] == eff) >= 1, eff


# --------------------------------------------------------------------------- root version, job config, results


def test_v000_base_stub_is_the_parent_of_v900():
    root, child = FIX / "v000-base", FIX / "v900-fixture"
    assert sorted(p.name for p in root.iterdir()) == ["manifest.json", "playbook", "rulebook.yaml", "rules", "team"]
    m = load_json(root / "manifest.json")
    validator(load_json(CONTRACTS / "manifest.schema.json")).validate(m)
    assert (m["name"], m["parent"], m["parent_sha256"], m["changes"]) == ("v000-base", None, None, [])
    c = load_json(child / "manifest.json")
    assert c["parent"] == "v000-base" and c["parent_sha256"] == reference_hash.hash_version(root)
    # Gate step 3 (frozen_content): playbook/, team/, limits and norms equal the parent's.
    for sub in ("playbook", "team"):
        a = {p.relative_to(root / sub): p.read_bytes() for p in (root / sub).rglob("*") if p.is_file()}
        b = {p.relative_to(child / sub): p.read_bytes() for p in (child / sub).rglob("*") if p.is_file()}
        assert a == b, sub
    ra, rb = (yaml.safe_load((d / "rulebook.yaml").read_text()) for d in (root, child))
    assert (ra["limits"], ra["norms"]) == (rb["limits"], rb["norms"])
    rb_schema = json.loads(fenced(CONTRACTS / "layouts.md", "json rulebook-schema")[0])
    validator(rb_schema).validate(ra)


def test_job_config_fixture():
    (schema,) = fenced(CONTRACTS / "layouts.md", "json job-config-schema")
    cfg = load_json(FIX / "job-config.json")
    validator(json.loads(schema)).validate(cfg)
    d = cfg["decorum"]
    assert d["version"] == "v900-fixture" and d["version_sha256"] == reference_hash.hash_version(FIX / "v900-fixture")
    assert d["kernel_sha256"] == load_json(FIX / "kernel.lock")["kernel_sha256"]
    assert d["rule_modes"] == {}


def _reward(trial: Path) -> tuple[int | None, str | None]:
    """layouts.md section 9.4: the first place that holds a reward of 0 or 1."""
    for place, path, source in (("regrade/reward.json", ["reward"], "regrade"),
                                ("verifier/reward.json", ["reward"], "verifier"),
                                ("result.json", ["verifier_result", "rewards", "reward"], "pier")):
        f = trial / place
        if not f.is_file():
            continue
        x = load_json(f)
        for k in path:
            x = x.get(k) if isinstance(x, dict) else None
        if isinstance(x, (int, float)) and not isinstance(x, bool) and x in (0, 1):
            return int(x), source
    return None, None


def test_results_complete_trials_rederive_from_their_folders():
    """Every trial of results-complete.json is what the collector (cli.md 5.7, layouts.md 8.5 and 9.4) derives."""
    r = load_json(FIX / "results-complete.json")
    for a in r["attempts"]:
        for t in a["trials"]:
            trial = (FIX / t["trial_dir"]).parents[1]
            assert trial.is_dir(), t["trial_dir"]
            cfg = load_json(trial / "config.json")
            assert Path(cfg["task"]["path"]).name == t["task"]
            summ = trial / "agent/decorum/summary.json"
            reward, source = _reward(trial)
            if not summ.is_file():
                exit_file = trial / "agent/decorum/kernel_exit.json"
                want = ("infra_error", "infra_invalid", "sandbox" if not exit_file.is_file() else None)
                assert (t["outcome"], t["validity"]) == want[:2], t
                if want[2]:
                    assert t["infra_reason"] == want[2]
                continue
            s = load_json(summ)
            if s["rule_errors"] > 0:
                assert (t["outcome"], t["validity"], t["infra_reason"]) == ("invalid", "rule_invalid", None)
            elif s["validity"] == "infra_invalid":
                assert (t["outcome"], t["infra_reason"]) == ("infra_error", s["infra_reason"])
            elif reward is None:
                assert (t["outcome"], t["infra_reason"]) == ("infra_error", "no_grade")
            else:
                assert (t["outcome"], t["reward"], t["grade_source"]) == (("passed", 1, source) if reward else ("failed", 0, source))
                assert t["cost_usd"] == s["cost_usd"] and t["end_reason"] == s["end_reason"]
            assert t["rule_errors"] == s["rule_errors"]
