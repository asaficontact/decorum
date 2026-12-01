"""The dataset file of decorum/evolver/contracts/layouts.md section 6 (phase 1 W3.9, Q-M3-9; the Evolver team's R-E-4):
`datasets.py save` writes schema_version, hash and task_meta and takes --dir; `datasets.py upgrade` adds them to an
older file without changing its ref; every committed dataset file, `swebench-pro-v2-all` included, validates against
the `dataset-schema` block of layouts.md, with the right hash and task_meta.

No network: the reference patches come from a fixture task root ($SWEPRO_DIR / $DEEPSWE_DIR, layouts.md section 7).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import datasets as D  # noqa: E402

ROOT = SCRIPTS.parents[1]
LAYOUTS = ROOT / "decorum" / "evolver" / "contracts" / "layouts.md"
CATALOG = {b: json.loads((D.CATALOG_DIR / f"{b}.json").read_text()) for b in D.BENCHMARKS}
PRO_IDS = [t["id"] for t in CATALOG["swebenchpro"]["tasks"]]
PATCH = "\n".join([
    "diff --git a/x.py b/x.py", "--- a/x.py", "+++ b/x.py", "@@ -1,3 +1,4 @@", " context",
    "-old", "+new", "+added", "\\ No newline at end of file", "",
])  # 3 changed lines


def dataset_schema() -> jsonschema.Draft202012Validator:
    [block] = re.findall(r"^```json dataset-schema[ \t]*\n(.*?)^```[ \t]*$", LAYOUTS.read_text(), flags=re.M | re.S)
    schema = json.loads(block)
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def assert_valid_dataset_file(path: Path) -> dict:
    """What every reader checks (layouts.md 6.1, 6.2, 6.3, 6.5): the schema, the slug, the hash, task_meta's ids."""
    data = json.loads(path.read_text())
    errors = [e.message for e in dataset_schema().iter_errors(data)]
    assert not errors, f"{path.name}: {errors}"
    assert D.SLUG_RE.fullmatch(path.stem) and path.stem == D.slugify(data["name"]), path.name
    assert data["hash"] == D.content_hash(data["benchmark"], data["tasks"]), f"{path.name}: wrong hash"
    assert list(data["task_meta"]) == data["tasks"], f"{path.name}: task_meta must hold exactly the tasks"
    return data


def pro_root(tmp_path: Path, ids: list[str], patch: str = PATCH) -> Path:
    """A SWEPRO_DIR whose tasks have a reference patch."""
    for t in ids:
        (tmp_path / "swepro" / "v2" / "tasks" / t / "solution").mkdir(parents=True)
        (tmp_path / "swepro" / "v2" / "tasks" / t / "solution" / "gold_patch.diff").write_text(patch)
    return tmp_path / "swepro"


def cli(*args: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / "datasets.py"), *args], capture_output=True, text=True,
                          env={**os.environ, **env}, timeout=60)


def test_patch_lines_count_added_and_removed_lines_only() -> None:
    assert D.patch_lines(PATCH) == 3
    assert D.patch_lines(PATCH.replace("\n", "\r\n")) == 3, "CR LF counts as LF"
    assert D.patch_lines("--- a/f\n+++ b/f\n---x\n") == 0, "a line starting with --- is a header"
    assert D.patch_lines("") == 0


def test_every_committed_dataset_file_validates() -> None:
    files = sorted(D.DATASETS_DIR.glob("*.json"))
    assert {"ansible-smoke", "swebench-pro-v2-all", "baseline-10", "collaborators-10", "hard-51"} <= {f.stem for f in files}
    for f in files:
        data = assert_valid_dataset_file(f)
        cat = {t["id"]: t for t in CATALOG[data["benchmark"]]["tasks"]}
        for t, m in data["task_meta"].items():
            assert (m["repo"], m["language"]) == (cat[t]["repo"], cat[t]["language"]), f"{f.name} {t}"


def test_the_whole_benchmark_file_lists_every_swebench_pro_task_in_catalog_order() -> None:
    data = assert_valid_dataset_file(D.DATASETS_DIR / "swebench-pro-v2-all.json")
    assert (data["name"], data["benchmark"]) == ("SWEBench Pro V2 all", "swebenchpro")
    assert data["tasks"] == PRO_IDS and len(PRO_IDS) == 642
    for t in CATALOG["swebenchpro"]["tasks"]:
        assert data["task_meta"][t["id"]] == {"repo": t["repo"], "language": t["language"], "patch_lines": t["patch_lines"]}
    assert re.search(r"SWE-bench_Pro-os.*commit [0-9a-f]{40}", data["description"]), "the dataset revision is recorded"


def test_save_dir_writes_a_schema_1_file_with_hash_and_task_meta(tmp_path: Path) -> None:
    ids = [PRO_IDS[5], PRO_IDS[2]]
    root = pro_root(tmp_path, ids)
    out = tmp_path / "splits"
    r = cli("save", "--name", "Evolve two", "--benchmark", "swebenchpro", "--tasks", *ids, "--dir", str(out), SWEPRO_DIR=str(root))
    assert r.returncode == 0, r.stderr
    path = out / "evolve-two.json"
    data = assert_valid_dataset_file(path)
    assert data["schema_version"] == 1 and data["tasks"] == ids, "the order is kept"
    cat = {t["id"]: t for t in CATALOG["swebenchpro"]["tasks"]}
    assert data["task_meta"] == {t: {"repo": cat[t]["repo"], "language": cat[t]["language"], "patch_lines": 3} for t in ids}
    assert f"evolve-two@{data['hash']}" in r.stdout
    assert not (D.DATASETS_DIR / "evolve-two.json").exists(), "--dir, not the shared folder"

    before = path.read_bytes()
    again = cli("save", "--name", "evolve TWO", "--benchmark", "swebenchpro", "--tasks", ids[0], "--dir", str(out), SWEPRO_DIR=str(root))
    assert again.returncode == 2 and "already exists" in again.stderr and path.read_bytes() == before


@pytest.mark.parametrize("case", ["no patch", "not in catalog", "unknown benchmark"])
def test_save_refuses_a_task_it_cannot_describe(tmp_path: Path, case: str) -> None:
    root = pro_root(tmp_path, [PRO_IDS[0]])
    args = {"no patch": ["--benchmark", "swebenchpro", "--tasks", PRO_IDS[0], PRO_IDS[1]],
            "not in catalog": ["--benchmark", "swebenchpro", "--tasks", "instance_nope__nope-1"],
            "unknown benchmark": ["--benchmark", "mmlu", "--tasks", PRO_IDS[0]]}[case]
    r = cli("save", "--name", "Refused", *args, "--dir", str(tmp_path / "out"), SWEPRO_DIR=str(root))
    assert r.returncode == 2, r.stderr
    assert {"no patch": "no reference patch", "not in catalog": "not in the swebenchpro catalog", "unknown benchmark": "invalid choice"}[case] in r.stderr
    assert not any((tmp_path / "out").glob("*.json")), "nothing is written"


def test_upgrade_adds_the_fields_without_changing_the_ref_and_leaves_a_new_file_alone(tmp_path: Path) -> None:
    ids = [PRO_IDS[7], PRO_IDS[1]]
    root = pro_root(tmp_path, ids)
    old = {"name": "Old pair", "benchmark": "swebenchpro", "description": "d", "how": "h",
           "created_at": "2026-10-30T04:26:53+00:00", "tasks": ids}
    path = tmp_path / "sets" / "old-pair.json"
    path.parent.mkdir()
    path.write_text(json.dumps(old, indent=2) + "\n")
    ref = cli("resolve", str(path), "--tasks-out", str(tmp_path / "l.tsv")).stdout

    r = cli("upgrade", str(path), SWEPRO_DIR=str(root))
    assert r.returncode == 0, r.stderr
    data = assert_valid_dataset_file(path)
    assert {k: data[k] for k in old} == old, "no other field changes"
    assert data["task_meta"][ids[0]]["patch_lines"] == 3
    assert cli("resolve", str(path), "--tasks-out", str(tmp_path / "l.tsv")).stdout == ref, "the ref is the same"

    upgraded = path.read_bytes()
    r = cli("upgrade", str(path), SWEPRO_DIR=str(tmp_path / "nowhere"))
    assert r.returncode == 0 and path.read_bytes() == upgraded, "a new-form file is checked and left byte for byte"


def test_upgrade_exits_2_on_a_missing_broken_or_undescribable_file_and_still_upgrades_the_others(tmp_path: Path) -> None:
    good_ids, bad_ids = [PRO_IDS[3]], [PRO_IDS[4]]
    root = pro_root(tmp_path, good_ids)
    sets = tmp_path / "sets"
    sets.mkdir()
    base = {"benchmark": "swebenchpro", "description": "", "how": "", "created_at": "2026-10-30T04:26:53+00:00"}
    (sets / "good.json").write_text(json.dumps({"name": "Good", **base, "tasks": good_ids}))
    (sets / "no-patch.json").write_text(json.dumps({"name": "No patch", **base, "tasks": bad_ids}))
    (sets / "broken.json").write_text("{not json")
    wrong = {"schema_version": 1, "name": "Wrong", **base, "tasks": good_ids, "hash": "000000000000",
             "task_meta": {good_ids[0]: {"repo": "a/b", "language": "go", "patch_lines": 0}}}
    (sets / "wrong.json").write_text(json.dumps(wrong))
    for name, message in (("missing.json", "no dataset file"), ("broken.json", "cannot read"),
                          ("no-patch.json", "no reference patch"), ("wrong.json", "hash to")):
        before = (sets / name).read_bytes() if (sets / name).exists() else None
        r = cli("upgrade", str(sets / "good.json"), str(sets / name), SWEPRO_DIR=str(root))
        assert r.returncode == 2 and message in r.stderr, (name, r.stderr)
        assert ((sets / name).read_bytes() if before is not None else None) == before
    assert_valid_dataset_file(sets / "good.json")


def test_upgrade_and_save_use_the_deepswe_reference_patch(tmp_path: Path) -> None:
    t = CATALOG["deepswe"]["tasks"][0]
    (tmp_path / "deep" / "tasks" / t["id"] / "solution").mkdir(parents=True)
    (tmp_path / "deep" / "tasks" / t["id"] / "solution" / "solution.patch").write_text("+a\n+b\n-c\n-d\n")
    r = cli("save", "--name", "Deep one", "--benchmark", "deepswe", "--tasks", t["id"], "--dir", str(tmp_path / "out"),
            DEEPSWE_DIR=str(tmp_path / "deep"))
    assert r.returncode == 0, r.stderr
    data = assert_valid_dataset_file(tmp_path / "out" / "deep-one.json")
    assert data["task_meta"][t["id"]] == {"repo": t["repo"], "language": t["language"], "patch_lines": 4}


def test_readers_refuse_a_stored_hash_that_is_not_the_contents(tmp_path: Path) -> None:
    src = D.DATASETS_DIR / "ansible-smoke.json"
    shutil.copy(src, tmp_path / "ansible-smoke.json")
    data = json.loads(src.read_text())
    (tmp_path / "tampered.json").write_text(json.dumps({**data, "name": "Tampered", "tasks": [PRO_IDS[0]]}))
    assert [d["slug"] for d in D.load_datasets(tmp_path)] == ["ansible-smoke"], "a file with a wrong hash is not listed"
    with pytest.raises(D.DatasetError, match="hash to"):
        D.load_dataset("tampered", tmp_path)
    r = cli("resolve", str(tmp_path / "tampered.json"), "--tasks-out", str(tmp_path / "l.tsv"))
    assert r.returncode == 2 and "hash to" in r.stderr
    r = cli("resolve", str(tmp_path / "ansible-smoke.json"), "--tasks-out", str(tmp_path / "l.tsv"))
    assert r.returncode == 0 and r.stdout.strip() == f"swebenchpro\tansible-smoke@{data['hash']}"
    with pytest.raises(D.DatasetError, match="no dataset"):  # load_dataset takes slugs, never paths (viewer URLs)
        D.load_dataset("../ansible-smoke", tmp_path / "sub")
