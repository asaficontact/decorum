"""E5 part 2 (06 WE5.7; 07 Q-E5-3 reduced form, the loop half of Q-E5-1 and EA-53): the loop over the tree's real
`evaluate.sh` with `backend: faux`, through `backend.EvaluateShBackend`.

The tree is built with `make_tree(faux=True)`: it holds this branch's `evaluate.sh` and `collect.py`, so faux records
`hash kernel` of this tree, the value of the test's stand-in `kernel.lock` (`contracts/cli.md` section 6.1). Its
`evaluate.sh` is replaced by a wrapper that appends every argument vector it receives to `calls.jsonl` and then runs
the real collector: what is compared is what the process received.

(a) Contract: every call the loop makes in one flagged and one rejected round (and the noise run, and the dry-run
pre-flight of `init`) is the command line of `02` section 6.3 and `cli.md` section 8.3.
(b) Scripted outcomes: a rewards file keyed by version hash (`DECORUM_FAUX_REWARDS`, cli.md 6.2), with a behaviour
activation per version (the Silo surface's: blocks by the rule the fake proposer's `good` patch adds, `collect.py`
applying the fake backend's semantics), drives one round to `flagged`, one to `rejected:canary_no_activation` and one
to `rejected:below_parent_mean`. Every call is `--mode silo` and `c000` is the Silo base `v000-silo-base`.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from e1_support import ACTIVATION, BASE_VERSION, NEVER, TASKS, Env, config
from loop import dataset_file, evolve, hashes
from loop.fake.backend import FakeCommands
from loop.fake.proposer import apply_patch



def base_dir(tree: Path) -> Path:
    return tree / "decorum" / "evolver_silo" / "versions" / BASE_VERSION  # c000 (run.base_version)

CAPTURE = "calls.jsonl"
CONCURRENCY = {"noise": 4, "canary": 3, "full": 4, "sentinel": 1, "parent_rerun": 4, "confirm": 3, "fresh": 4}
ABORTS = ("noise", "full", "parent_rerun", "fresh")  # the calls with --abort-after-invalid 3 (02 section 6.3)
CAPS = {"canary": 8, "full": 45, "sentinel": 12, "parent_rerun": 45, "confirm": 12, "fresh": 45, "noise": 45}


def child_sha(tree: Path) -> str:
    """`hash version` of the child the fake proposer's `good` patch makes from the Silo base (the patch's files do
    not depend on the round), computed as the loop will: `new_version.sh` (faked), then the patch."""
    scratch = tree.parent / "child-sha"
    versions = scratch / "versions"
    versions.mkdir(parents=True)
    shutil.copytree(base_dir(tree), versions / BASE_VERSION)
    assert FakeCommands(None, "0" * 64).new_version(BASE_VERSION, "v001-r1", versions, scratch) == 0
    (scratch / "out").mkdir()
    data = dataset_file.load(tree / "decorum" / "evolver_silo" / "splits" / "evolve-20.json")
    apply_patch("good", versions / "v001-r1", scratch / "out",
                {"treatment": NEVER, "repos": {t: m["repo"] for t, m in data.task_meta.items()}})
    sha = hashes.hash_version(versions / "v001-r1")
    shutil.rmtree(scratch)
    return sha


def entry(reward: int, count: int) -> list:
    """One attempt's rewards-file entry with a behaviour activation (`count` blocks by the patch's rule)."""
    return [{"reward": reward, "activation": [{**ACTIVATION, "count": count}]}]


BASE = {t: entry(0 if t in NEVER else 1, 0) for t in TASKS}  # the base never passes NEVER, shows no signature
CHILDREN = {
    "flagged": {t: entry(1, 1) for t in TASKS},
    "rejected:canary_no_activation": {t: entry(1, 0) for t in TASKS},
    "rejected:below_parent_mean": {t: entry(1 if t in NEVER else 0, 1) for t in TASKS},
}


def write_rewards(root: Path, name: str, child: dict | None, child_hash: str | None) -> Path:
    data = {hashes.hash_version(base_dir(root / "tree")): BASE}
    if child is not None:
        data[child_hash] = child
    path = root / "rewards" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1))
    return path


def capture_wrapper(tree: Path, capture: Path) -> None:
    """Replace the tree's `evaluate.sh` by one that records its arguments, then runs the real collector."""
    evaluate = tree / "decorum" / "evolver_silo" / "evaluate.sh"
    record = "import json, sys; open(sys.argv[1], 'a').write(json.dumps(sys.argv[2:]) + '\\n')"
    evaluate.write_text("#!/usr/bin/env bash\n"
                        f"{sys.executable} -c \"{record}\" '{capture}' \"$@\"\n"
                        f"exec python3 '{evaluate.parent / 'collect.py'}' evaluate \"$@\"\n")
    evaluate.chmod(0o755)


@pytest.fixture(scope="module")
def faux_template(tmp_path_factory):
    """A faux run after `init` and its two-pass noise run (subprocesses), and the child's hash."""
    root = tmp_path_factory.mktemp("faux")
    cfg = config(root, backend="faux", stop={"max_rounds": 1})
    env = Env(root, None, cfg, {"seed": 3}, run="template", faux=True)
    capture_wrapper(env.tree, root / CAPTURE)
    rewards = write_rewards(root, "base", None, None)
    for command in ("init", "noise"):
        args = ["--config", str(env.config_path)] if command == "init" else []
        done = env.evolve_proc(command, *args, env={"DECORUM_FAUX_REWARDS": str(rewards)})
        assert done.returncode == 0, done.stderr
    return env, child_sha(env.tree)


def calls(root: Path) -> list[list[str]]:
    path = root / CAPTURE
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def flags(argv: list[str]) -> tuple[list[str], dict[str, list[str]], set[str]]:
    """(positional arguments, value flags, switches) of one evaluate.sh argument vector."""
    switches = {"--resume", "--no-manifest-write", "--allow-unlocked", "--dry-run"}
    pos, values, seen, i = [], {}, set(), 0
    while i < len(argv):
        if argv[i] in switches:
            seen.add(argv[i])
            i += 1
        elif argv[i].startswith("--"):
            values.setdefault(argv[i], []).append(argv[i + 1])
            i += 2
        else:
            pos.append(argv[i])
            i += 1
    return pos, values, seen


def check_call(argv: list[str], run_dir: Path, tree: Path) -> str:
    """One call against 02 section 6.3 and cli.md 8.3; returns its out folder relative to the run."""
    pos, values, switches = flags(argv)
    out = Path(values["--out"][0])
    rel = out.relative_to(run_dir)
    assert rel.parts[0] == "host" and rel.parts[2] == "eval", rel
    stage, n = out.name.rsplit("-", 1)
    cid = rel.parts[1]
    assert pos[1] == str(tree / "decorum" / "evolver_silo" / "splits" / "evolve-20.json")  # a dataset file path
    owner = Path(pos[0]).parent.name
    assert Path(pos[0]) == run_dir / "candidates" / owner / "version"
    if stage in ("sentinel", "parent_rerun"):
        assert owner != cid  # the parent's version; the out folder is under the child's host/ (EA-6)
    else:
        assert owner == cid
    single = {k: v[0] for k, v in values.items() if k != "--rule-mode"}
    assert values["--rule-mode"] == ["all=enforce"] and values["--mode"] == ["silo"]
    assert single["--backend"] == "faux" and single["--retry-infra"] == "1" and single["--attempts"] == "1"
    assert int(single["--concurrency"]) == CONCURRENCY[stage]
    assert 0 < float(single["--max-cost-usd"]) <= CAPS[stage]
    assert ("--abort-after-invalid" in single) == (stage in ABORTS)
    if stage in ABORTS:
        assert single["--abort-after-invalid"] == "3"
    assert ("--tasks" in single) == (stage in ("canary", "sentinel", "confirm")), argv
    assert "--no-manifest-write" in switches and "--allow-unlocked" not in switches
    assert "--resume" not in switches and "--dry-run" not in switches
    assert set(values) <= {"--mode", "--rule-mode", "--backend", "--retry-infra", "--max-cost-usd", "--out",
                           "--attempts", "--concurrency", "--tasks", "--abort-after-invalid"}
    return str(rel)


def run_case(faux_template, monkeypatch, outcome: str, tag: str) -> tuple[Env, list[list[str]]]:
    """One round of a clone of the template; the calls it made, in the order the processes started (the two calls
    of the stage 2 window start together)."""
    template, sha = faux_template
    case = template.clone(f"{tag}-" + outcome.replace(":", "-").replace("_", "-"), monkeypatch)
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(write_rewards(template.root, outcome, CHILDREN[outcome], sha)))
    before = len(calls(template.root))
    assert case.evolve("run") == evolve.OK
    return case, calls(template.root)[before:]


@pytest.mark.parametrize("outcome", sorted(CHILDREN))
def test_q_e5_3_b_scripted_outcomes_through_the_rewards_file(faux_template, monkeypatch, outcome):
    """Q-E5-3 (b): the child's entry, keyed by its version hash, decides the round; the behaviour activation sets
    the rule blocks the canary gate reads; faux costs nothing and is recorded as `source: results`, usd 0; no
    host lock is taken; one fingerprint line per call."""
    case, made = run_case(faux_template, monkeypatch, outcome, "b")
    _, sha = faux_template
    assert case.meta("c001")["version_sha256"] == sha  # the rewards file's key is the child's hash
    assert case.decision("c001")["outcome"] == outcome, case.decision("c001")["summary"]
    activation = case.meta("c001")["canary"]["activation"]
    assert set(activation.values()) == ({0} if outcome == "rejected:canary_no_activation" else {1})
    eval_entries = [e for e in case.spend()["entries"] if e["bucket"] not in ("proposer", "repair")]
    assert eval_entries and all(e["usd"] == 0 and e["source"] == "results" for e in eval_entries)
    assert not (case.root / "host-lock" / "evaluate.lock").exists()
    prints = [f for f in case.fingerprints() if f["candidate"] != "c000" or "noise" not in f["out"]]
    assert sorted(f["out"] for f in prints) == sorted(flags(a)[1]["--out"][0].split(f"/{case.run_dir.name}/", 1)[1]
                                                      for a in made)
    assert all(f["backend"] == "faux" and f["model_changed"] is False for f in case.fingerprints())


@pytest.mark.parametrize("outcome", ["flagged", "rejected:below_parent_mean"])
def test_q_e5_3_a_every_call_is_the_command_line_of_02_6_3(faux_template, monkeypatch, outcome):
    """Q-E5-3 (a): every evaluate.sh call of a flagged round and of a rejected round, as the process received it,
    is the command line of 02 section 6.3 / cli.md 8.3: the version folder in the archive, the EVOLVE dataset file
    path, the common flags (--mode silo --rule-mode all=enforce --backend faux --retry-infra 1
    --no-manifest-write --max-cost-usd <x> --out <run>/host/<cNNN>/eval/<stage>-<n>), each state's own flags, and
    no --resume (nothing crashed)."""
    case, made = run_case(faux_template, monkeypatch, outcome, "a")
    outs = [check_call(argv, case.run_dir, case.tree) for argv in made]
    stages = [Path(o).name for o in outs]
    stages[1:3] = sorted(stages[1:3])  # the stage 2 window starts both calls together (EA-29)
    if outcome == "flagged":
        assert stages == ["canary-1", "full-1", "sentinel-1", "confirm-1", "fresh-1"]
    else:  # ACC-1 fails: no confirmation call is bought
        assert stages == ["canary-1", "full-1", "sentinel-1"]
    sentinel = next(flags(a)[1]["--tasks"][0].split(",") for a in made if "sentinel-1" in flags(a)[1]["--out"][0])
    start = case.meta("c001")["sentinel"]
    assert sentinel == start["treatment"] + start["always"]


def test_q_e5_1_init_runs_the_dry_run_pre_flight_and_the_noise_calls(faux_template):
    """Q-E5-1 (the loop half), EA-53, EA-49: `init` calls `evaluate.sh ... --dry-run` once with the common flags
    (no fingerprint line, no results.json); the noise run is `noise.passes` one-pass calls of 02 section 6.3."""
    template, _ = faux_template
    made = calls(template.root)
    dry = flags(made[0])
    assert "--dry-run" in dry[2] and dry[0][0] == str(template.run_dir / "candidates" / "c000" / "version")
    assert dry[1]["--backend"] == ["faux"] and dry[1]["--rule-mode"] == ["all=enforce"]
    assert "launch: faux attempt=1" in (template.run_dir / "host" / "dry-run.log").read_text()
    noise = [check_call(argv, template.run_dir, template.tree) for argv in made[1:3]]
    assert noise == ["host/c000/eval/noise-1", "host/c000/eval/noise-2"]
    assert [f["out"] for f in template.fingerprints()] == noise  # the dry run writes no fingerprint line


def test_q_e5_1_init_exits_2_when_the_pre_flight_fails(tmp_path, monkeypatch):
    """EA-53: a failed dry run (here a rewards file that breaks cli.md 6.2) makes `init` exit 2 and leave no run."""
    bad = tmp_path / "bad-rewards.json"
    bad.write_text(json.dumps({"not-a-hash": {}}))
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(bad))
    env = Env(tmp_path, monkeypatch, config(tmp_path, backend="faux"), {"seed": 3}, faux=True)
    assert env.evolve("init") == evolve.ENV
    assert not env.run_dir.exists()


def test_faux_without_a_scenario_needs_one_only_for_the_fake_proposer(tmp_path, monkeypatch):
    """`backend: faux` reads a scenario only for the fake proposer (and, when given, for the faked check.sh and
    new_version.sh): with `proposer.kind: fake` and no scenario, `init` exits 2."""
    env = Env(tmp_path, monkeypatch, config(tmp_path, backend="faux"), {"seed": 3}, faux=True)
    monkeypatch.delenv("DECORUM_FAKE_SCENARIO")
    assert env.evolve("init") == evolve.ENV and not env.run_dir.exists()


def test_f1_a_canary_stopped_by_max_cost_keeps_its_pending_infra_trial(faux_template, monkeypatch):
    """EA-19 (E3 re-review F1): a canary whose first trial is infra_invalid and whose next trial reaches the cost
    cap stops before the retry job; no later run of that call is collected, so the infra trial is archived as it
    stands (`infra_invalid`, once), the round is `void:budget`, and G2.4-style counts see it."""
    template, sha = faux_template
    case = template.clone("f1-canary", monkeypatch)
    child = {t: entry(1, 1) for t in TASKS}
    child[NEVER[0]] = ["infra_error"]
    child[NEVER[1]] = [{"reward": 1, "cost_usd": 100, "activation": [{**ACTIVATION, "count": 1}]}]
    monkeypatch.setenv("DECORUM_FAUX_REWARDS", str(write_rewards(template.root, "f1", child, sha)))
    assert case.evolve("run") == evolve.CAP
    assert case.decision("c001")["outcome"] == "void:budget"
    from loop.archive import Archive
    canary = [a for a in Archive(case.run_dir).attempts("c001") if a["source"]["out"] == "host/c001/eval/canary-1"]
    infra = [a for a in canary if a["task"] == NEVER[0]]
    assert len(infra) == 1 and infra[0]["validity"] == "infra_invalid" and infra[0]["infra_retries"] == 0
