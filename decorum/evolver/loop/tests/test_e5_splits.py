"""Q-E5-4: the three splits (E-15b; phase 2 05 XP-1 to XP-7, 02 section 5.13).

Free tests run `make_splits.py` on a synthetic benchmark built here (eight repositories in four languages, a smoke
dataset, a development set, environment faults and a task folder per id). The `needs_m3` test runs it on the
whole-benchmark file phase 1 saves before `phase1-m3` and compares a split with `datasets.py save --dir`.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import jsonschema
import pytest
from e5_support import load

from conftest import CONTRACTS, EVOLVER, REPO_ROOT, normalise_timestamps

from loop import dataset_file, make_splits

SCRIPT = EVOLVER / "loop" / "make_splits.py"
SEED = "decorum-e5-test-seed"
REPOS = {"org/alpha": ("python", 16), "org/beta": ("go", 14), "org/gamma": ("js", 18), "org/delta": ("python", 12),
         "org/epsilon": ("go", 20), "org/zeta": ("ts", 10), "org/eta": ("js", 15), "org/smoke": ("python", 14)}
HELD = ("validation", "test")
SPLITS = {"evolve": ("evolve-20", 20), "validation": ("validation-20", 20), "test": ("test-30", 30)}
DATASET_SCHEMA = json.loads(re.search(r"```json dataset-schema\n(.*?)```", (CONTRACTS / "layouts.md").read_text(),
                                      re.S)[1])


def write_dataset(path: Path, name: str, tasks: list[str], meta: dict) -> Path:
    data = {"schema_version": 1, "name": name, "benchmark": "swebenchpro", "description": "", "how": "E5 test",
            "created_at": "2026-12-02T12:00:00Z", "tasks": tasks,
            "hash": dataset_file.content_hash("swebenchpro", tasks), "task_meta": {t: meta[t] for t in tasks}}
    path.write_text(json.dumps(data, indent=2))
    return path


@pytest.fixture
def bench(tmp_path) -> dict:
    """A synthetic benchmark and its side files; returns the paths and the facts the checks need."""
    meta, tasks = {}, []
    for repo, (language, n) in REPOS.items():
        for i in range(n):
            t = f"instance_{repo.replace('/', '__')}-{hashlib.sha1(f'{repo}{i}'.encode()).hexdigest()}-vnan"
            tasks.append(t)
            meta[t] = {"repo": repo, "language": language, "patch_lines": (i * 37) % 97 + 1}
    swepro = tmp_path / "swepro"
    for t in tasks:
        (swepro / "v2" / "tasks" / t).mkdir(parents=True)
        (swepro / "v2" / "tasks" / t / "instruction.md").write_text(f"Fix the bug of {t}.\n")
    by_repo = {r: [t for t in tasks if meta[t]["repo"] == r] for r in REPOS}
    smoke = [by_repo["org/smoke"][3]]
    dev = by_repo["org/alpha"][:3] + by_repo["org/gamma"][:2] + by_repo["org/epsilon"][5:6]
    faults = [by_repo["org/beta"][0], by_repo["org/eta"][7]]
    d = tmp_path / "datasets"
    d.mkdir()
    (tmp_path / "faults.txt").write_text("# environment faults\n" + "\n".join(faults) + "\n")
    return {"bench": write_dataset(d / "synthetic-all.json", "Synthetic all", tasks, meta),
            "smoke": write_dataset(d / "smoke.json", "Smoke", smoke, meta),
            "dev": write_dataset(d / "dev-set.json", "Dev set", dev, meta),
            "faults_file": tmp_path / "faults.txt", "faults": faults, "dev_tasks": dev, "smoke_tasks": smoke,
            "meta": meta, "swepro": swepro, "tmp": tmp_path}


def run_splits(b: dict, out: Path, *extra: str, seed: str = SEED) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--seed", seed, "--dataset-revision", "synthetic-1",
                           "--env-faults", str(b["faults_file"]), "--benchmark", str(b["bench"]), "--smoke",
                           str(b["smoke"]), "--dev-tasks", str(b["dev"]), "--out-dir", str(out), *extra],
                          capture_output=True, text=True, env={"SWEPRO_DIR": str(b["swepro"]), "PATH": "/usr/bin:/bin"})


def split_tasks(out: Path) -> dict[str, list[str]]:
    return {s: load(out / f"{slug}.json")["tasks"] for s, (slug, _) in SPLITS.items()}


def test_q_e5_4_sizes_disjoint_exclusions_and_strata(bench):
    out = bench["tmp"] / "splits"
    p = run_splits(bench, out)
    assert p.returncode == 0, p.stderr
    meta = bench["meta"]
    tasks = split_tasks(out)
    assert {s: len(t) for s, t in tasks.items()} == {"evolve": 20, "validation": 20, "test": 30}
    repos = {s: {meta[t]["repo"] for t in ts} for s, ts in tasks.items()}
    assert not (repos["evolve"] & repos["validation"] or repos["evolve"] & repos["test"]
                or repos["validation"] & repos["test"])
    held_out = tasks["validation"] + tasks["test"]
    assert not {meta[t]["repo"] for t in held_out} & {"org/smoke"}
    assert not set(bench["smoke_tasks"]) & {t for ts in tasks.values() for t in ts}
    assert not set(bench["faults"]) & {t for ts in tasks.values() for t in ts}
    assert not set(bench["dev_tasks"]) & set(held_out)
    for s, ts in tasks.items():
        assert len({meta[t]["language"] for t in ts}) >= 2
        assert max(Counter(meta[t]["repo"] for t in ts).values()) * 2 <= len(ts)
    lock = load(out / "splits.lock.json")
    assert set(lock) == {"dataset_revision", "seed_string", "script_commit", "created_at", "repositories", "splits",
                         "exclusions"}
    assert (lock["seed_string"], lock["dataset_revision"]) == (SEED, "synthetic-1")
    assert re.fullmatch(r"[0-9a-f]{40}", lock["script_commit"])
    assert len(lock["exclusions"]) == 5 and all(set(e) == {"what", "from", "reason", "count"}
                                                for e in lock["exclusions"])
    assert [e["count"] for e in lock["exclusions"]] == [14, 1, 6, 2, 0]
    assert lock["exclusions"][4]["what"].endswith(": none")
    for s, (slug, size) in SPLITS.items():
        f = out / f"{slug}.json"
        data = load(f)
        jsonschema.Draft202012Validator(DATASET_SCHEMA).validate(data)
        ds = dataset_file.load(f)  # hash and task_meta checked by the reader
        assert lock["splits"][s] == {"name": slug, "hash": ds.hash, "tasks": size}
        assert f"{slug}@{ds.hash}" == ds.ref
        for t in ds.tasks:  # every id resolves to its text and metadata as layouts.md 7 says
            assert dataset_file.task_text(ds.benchmark, t, {"SWEPRO_DIR": str(bench["swepro"])}) == \
                   f"Fix the bug of {t}.\n"
            assert ds.task_meta[t] == meta[t]
    assert {r: v["split"] for r, v in lock["repositories"].items()} == {
        meta[t]["repo"]: s for s, ts in tasks.items() for t in ts}
    assert all(v["tasks"] == sum(meta[t]["repo"] == r for t in tasks[v["split"]])
               for r, v in lock["repositories"].items())


def test_q_e5_4_the_same_inputs_and_seed_rebuild_the_same_lists(bench):
    first, second = bench["tmp"] / "one", bench["tmp"] / "two"
    assert run_splits(bench, first).returncode == 0
    assert run_splits(bench, second).returncode == 0  # a second process
    assert split_tasks(first) == split_tasks(second)
    assert load(first / "splits.lock.json")["repositories"] == load(second / "splits.lock.json")["repositories"]
    third = bench["tmp"] / "three"
    assert run_splits(bench, third, seed=SEED + "-other").returncode == 0
    assert split_tasks(third) != split_tasks(first)


def test_q_e5_4_draws_are_sha256_order_as_sha256sum_computes_it(bench):
    """Step 3 rebuilt in a shell: within each repository, the picks are the first of each median half."""
    out = bench["tmp"] / "splits"
    assert run_splits(bench, out).returncode == 0
    meta, tasks = bench["meta"], split_tasks(out)
    ids = "\n".join(meta) + "\n"
    shell = subprocess.run(["sh", "-c", 'while read x; do printf "%s %s\\n" "$(printf "%s" "$SEED:$x" | sha256sum '
                                        '| cut -c1-64)" "$x"; done'],
                           input=ids, capture_output=True, text=True, env={"SEED": SEED, "PATH": "/usr/bin:/bin:/sbin"})
    assert shell.returncode == 0, shell.stderr
    key = {x: h for h, x in (line.split() for line in shell.stdout.splitlines())}
    assert key == {t: hashlib.sha256(f"{SEED}:{t}".encode()).hexdigest() for t in meta}
    lock = load(out / "splits.lock.json")
    excluded = set(bench["smoke_tasks"]) | set(bench["faults"])
    for repo, info in lock["repositories"].items():
        held_out = info["split"] != "evolve"
        pool = sorted((t for t in meta if meta[t]["repo"] == repo and t not in excluded
                       and not (held_out and t in bench["dev_tasks"])), key=lambda t: (meta[t]["patch_lines"], t))
        lower, upper = pool[:len(pool) // 2], pool[len(pool) // 2:]
        q = info["tasks"]
        want = sorted(lower, key=key.get)[:q // 2] + sorted(upper, key=key.get)[:q - q // 2]
        assert sorted(want) == sorted(t for t in tasks[info["split"]] if meta[t]["repo"] == repo), repo


def test_q_e5_4_quotas_and_median_draw():
    assert make_splits.quotas(20, ["b/x", "a/y", "c/z"]) == {"a/y": 7, "b/x": 7, "c/z": 6}
    by_size = ["t1", "t2", "t3", "t4", "t5"]  # lower half t1, t2; upper t3, t4, t5
    picks = make_splits.draw("s", by_size, 3)
    assert len(picks) == 3 and len(set(picks) & {"t1", "t2"}) == 1
    assert make_splits.draw("s", by_size, 6) is None  # 3 from a lower half of 2: not possible
    assert make_splits.sha_order("s", ["a", "b", "c"]) == sorted(
        "abc", key=lambda x: hashlib.sha256(f"s:{x}".encode()).hexdigest())


def test_q_e5_4_a_repository_too_small_for_any_quota_is_excluded_as_its_own_row(bench):
    """Clarification of XP-4: a repository whose runnable tasks cannot fill the smallest quota of any split."""
    data, meta = load(bench["bench"]), bench["meta"]
    tiny = [f"instance_org__tiny-{hashlib.sha1(f'tiny{i}'.encode()).hexdigest()}-vnan" for i in range(4)]
    for i, t in enumerate(tiny):
        meta[t] = {"repo": "org/tiny", "language": "ts", "patch_lines": 10 + i}
        (bench["swepro"] / "v2" / "tasks" / t).mkdir(parents=True)
        (bench["swepro"] / "v2" / "tasks" / t / "instruction.md").write_text(f"Fix the bug of {t}.\n")
    write_dataset(bench["bench"], data["name"], data["tasks"] + tiny, meta)
    out = bench["tmp"] / "four"  # four runnable tasks fill a quota of 4 (two from each half): it takes part
    assert run_splits(bench, out).returncode == 0
    assert load(out / "splits.lock.json")["exclusions"][4]["count"] == 0
    bench["faults_file"].write_text("\n".join(bench["faults"] + tiny[:3]) + "\n")
    out = bench["tmp"] / "one"  # one runnable task fills no quota: before the rule, no assignment existed
    p = run_splits(bench, out)
    assert p.returncode == 0, p.stderr
    lock = load(out / "splits.lock.json")
    row = lock["exclusions"][4]
    assert row == {"what": "the repositories whose eligible tasks cannot fill the smallest XP-4 quota of any split: "
                           "org/tiny (4 tasks, 1 eligible)", "from": ["evolve", "validation", "test"],
                   "reason": "too few runnable tasks for an XP-4 quota", "count": 1}
    assert lock["exclusions"][3]["count"] == 5 and "org/tiny" not in lock["repositories"]
    assert not set(tiny) & {t for ts in split_tasks(out).values() for t in ts}
    assert {s: len(t) for s, t in split_tasks(out).items()} == {"evolve": 20, "validation": 20, "test": 30}


def test_q_e5_4_too_few_bound_and_repeat():
    def pools(**sizes):
        return {s: {r: [f"{r}{i}" for i in range(n)] for r, n in sizes.items()} for s in ("evolve", "validation", "test")}
    # 9 repositories: a split holds at most 5, so the smallest quotas are 4, 4 and 6; 3 tasks fill none of them
    big = {f"r{i}": 40 for i in range(8)}
    assert make_splits.too_few("s", pools(**big, small=3), sorted([*big, "small"])) == ["small"]
    assert make_splits.too_few("s", pools(**big, small=4), sorted([*big, "small"])) == []
    # 7 repositories: at most 3 per split (quotas 6, 6, 10); dropping a 5 leaves 6 (at most 2: quotas 10, 10, 15)
    mid = {f"r{i}": 40 for i in range(5)}
    assert make_splits.too_few("s", pools(**mid, five=5, nine=9), sorted([*mid, "five", "nine"])) == ["five", "nine"]


def test_q_e5_4_several_development_sets_are_all_held_out(bench):
    meta = bench["meta"]
    second = sorted(t for t in meta if meta[t]["repo"] == "org/zeta")[:4]
    extra = write_dataset(bench["tmp"] / "datasets" / "dev-two.json", "Dev two", second, meta)
    out = bench["tmp"] / "splits"
    assert run_splits(bench, out, "--dev-tasks", str(extra)).returncode == 0  # a second --dev-tasks
    held_out = set(split_tasks(out)["validation"] + split_tasks(out)["test"])
    assert not held_out & set(second)
    load_ = dataset_file.load
    plan = make_splits.build(SEED, load_(bench["bench"]), load_(bench["smoke"]), [load_(bench["dev"]), load_(extra)],
                             set(bench["faults"]))
    assert plan.exclusions[2]["count"] == 10 and "dev-two@" in plan.exclusions[2]["what"]
    assert not {t for s in HELD for t in plan.splits[s]} & (set(second) | set(bench["dev_tasks"]))


def test_q_e5_4_refusals_exit_2(bench):
    out = bench["tmp"] / "splits"
    assert run_splits(bench, out).returncode == 0
    p = run_splits(bench, out)
    assert p.returncode == 2 and "built once" in p.stderr  # never over an existing split or lock
    old = bench["tmp"] / "old.json"
    old.write_text(json.dumps({k: v for k, v in load(bench["smoke"]).items() if k not in ("schema_version",)}))
    p = run_splits(bench, bench["tmp"] / "o2", "--smoke", str(old))
    assert p.returncode == 2 and "schema_version" in p.stderr
    bench["faults_file"].write_text("no-such-task\n")
    assert run_splits(bench, bench["tmp"] / "o3").returncode == 2
    (bench["swepro"] / "v2" / "tasks").rename(bench["tmp"] / "moved")
    bench["faults_file"].write_text("")
    p = run_splits(bench, bench["tmp"] / "o4")
    assert p.returncode == 2 and "instruction text" in p.stderr and not (bench["tmp"] / "o4").exists()


@pytest.mark.parametrize("change", [lambda m: m.pop("patch_lines"), lambda m: m.update(repo="no-slash"),
                                    lambda m: m.update(language="Python"), lambda m: m.update(patch_lines=-1),
                                    lambda m: m.update(extra=1)])
def test_q_e5_4_task_meta_is_checked_as_layouts_6_3_says(bench, change):
    data = load(bench["bench"])
    change(data["task_meta"][data["tasks"][0]])
    bench["bench"].write_text(json.dumps(data))
    p = run_splits(bench, bench["tmp"] / "splits")
    assert p.returncode == 2 and "task_meta of" in p.stderr and "Traceback" not in p.stderr


def test_q_e5_4_a_failed_write_leaves_nothing_and_can_be_run_again(bench, monkeypatch):
    out = bench["tmp"] / "splits"
    argv = ["--seed", SEED, "--dataset-revision", "synthetic-1", "--env-faults", str(bench["faults_file"]),
            "--benchmark", str(bench["bench"]), "--smoke", str(bench["smoke"]), "--dev-tasks", str(bench["dev"]),
            "--out-dir", str(out)]
    monkeypatch.setenv("SWEPRO_DIR", str(bench["swepro"]))
    link, calls = make_splits.os.link, []

    def failing_link(src, dst):
        calls.append(dst)
        if len(calls) == 4:  # the lock, after the three split files
            raise OSError(28, "No space left on device")
        link(src, dst)

    monkeypatch.setattr(make_splits.os, "link", failing_link)
    assert make_splits.main(argv) == 2
    assert list(out.iterdir()) == []  # neither a split file nor the staging folder is left
    monkeypatch.setattr(make_splits.os, "link", link)
    assert make_splits.main(argv) == 0
    assert sorted(p.name for p in out.iterdir()) == ["evolve-20.json", "splits.lock.json", "test-30.json",
                                                     "validation-20.json"]


def test_q_e5_4_splits_are_git_ignored_and_no_result_file_is_an_input():
    for name in ("evolve-20.json", "validation-20.json", "test-30.json", "splits.lock.json"):
        r = subprocess.run(["git", "-C", str(REPO_ROOT), "check-ignore", "-q", f"decorum/evolver/splits/{name}"])
        assert r.returncode == 0, name
    help_text = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True).stdout
    options = help_text[help_text.index("options:"):]
    assert set(re.findall(r"--[a-z][a-z-]+", options)) == {"--help", "--seed", "--dataset-revision", "--env-faults",
                                                             "--benchmark", "--smoke", "--dev-tasks", "--out-dir"}


@pytest.mark.needs_m3
def test_q_e5_4_real_benchmark_and_datasets_py_save(tmp_path):
    """On the whole-benchmark file (layouts.md 6.4, W3.9); task text from SWEPRO_DIR or the checkout's clone."""
    faults = tmp_path / "faults.txt"
    faults.write_text("")
    out = tmp_path / "splits"
    p = subprocess.run([sys.executable, str(SCRIPT), "--seed", SEED, "--dataset-revision", "test",
                        "--env-faults", str(faults), "--out-dir", str(out)], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    tasks = split_tasks(out)
    assert {s: len(t) for s, t in tasks.items()} == {"evolve": 20, "validation": 20, "test": 30}
    smoke = dataset_file.load(REPO_ROOT / "base_forum" / "tasks" / "datasets" / "ansible-smoke.json")
    assert not set(smoke.tasks) & {t for ts in tasks.values() for t in ts}
    saved = tmp_path / "saved"
    for slug, ids in ((s, tasks[k]) for k, (s, _) in SPLITS.items()):  # the files save --dir would write, byte for byte
        ours = out / f"{slug}.json"
        p = subprocess.run([sys.executable, str(REPO_ROOT / "base_forum" / "scripts" / "datasets.py"), "save",
                            "--name", slug, "--benchmark", "swebenchpro", "--tasks", *ids, "--description",
                            load(ours)["description"], "--dir", str(saved)], capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        assert normalise_timestamps(ours.read_text()) == normalise_timestamps((saved / f"{slug}.json").read_text())
