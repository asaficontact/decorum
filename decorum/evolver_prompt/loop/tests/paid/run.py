#!/usr/bin/env python3
"""The paid tests and the live container tests (07-test-plan.md sections 1 and 2; 06 rule 3). Not collected by pytest.

    DECORUM_PAID_TESTS=1 python3 decorum/evolver_prompt/loop/tests/paid/run.py <Q-id> --max-cost-usd <x> [options]

A test runs only by this command, only with DECORUM_PAID_TESTS=1, and only with an explicit cap no higher than its
own (07 section 8). It writes `decorum/evolver_prompt/runs/paid-tests/<Q-id>/report.json`: the test id, the command, the
cap, the spend with its estimated share, the isolation level, and pass or fail per criterion (07 section 7).

| Test | Cap | What it needs |
|---|---|---|
| Q-E4-10 | $0 (no model) | Docker; `--base-image` (default: the proposer image of `loop/container/`); `--cli` |
| Q-E4-10-gate | $0 (no model) | Docker, the proposer image: the real `check.sh --workspace` twice in the container |
| Q-E4-8 | at most $10 (one session) | Docker, the proposer image, `--config` (`proposer.*`), the key `key_env` names |
| Q-E6-3 | at most $5 (one real trial) | `phase1-m4`; the trial model keys the launcher reads; Docker (`--backend local`) |
| Q-E6-4 | at most $8 (three trials, a kill, a resume) | the same; `--dataset` an EVOLVE dataset file, 3 tasks taken |
| Q-E6-5 | at most $4 (a call cap of $0.05, below one trial, stops the call) | the same; two tasks of `--dataset` |

The E6 tests (07 Q-E6-3 to Q-E6-5; EA-39) call `evaluate.sh` with `--allow-unlocked` only while no
`decorum/evolver/kernel.lock` exists (until `phase1-m6a`); once it exists every call runs locked (a note is printed),
and Q-E6-3 checks a locked trial instead of the refusal of an unlocked one. `--version` (default `v000-base`) and
`--backend` (default `local`) choose what runs; the spend is the calls' own `summary.cost_usd`, and the test's cap
holds across its calls: each call gets only what the earlier calls (on other out folders) left of it.

    python3 decorum/evolver_prompt/loop/tests/paid/run.py <Q-E6-3|Q-E6-4|Q-E6-5> --recheck <out folder> [--report <file>]

re-evaluates a test's criteria from the out folder of an earlier paid call, launching nothing (no spend; no
DECORUM_PAID_TESTS needed), and writes the report (the earlier report.json is kept beside it). What only the launch
knew (an exit code, the call refused without --allow-unlocked) is read from the folder where it can be
(`complete`, `stopped`, a trial cut short) and otherwise left out and listed under `not_rechecked`.
"""

if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
    import sys
    from pathlib import Path

    _here = Path(__file__).resolve().parent
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
    sys.path.insert(0, str(_here.parents[2]))

import argparse
import importlib.util
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path


from loop import proposer, workspace

TESTS = Path(__file__).resolve().parents[1]
EVOLVER = TESTS.parents[1]  # decorum/evolver_prompt (this clone)
SHARED = EVOLVER.parent / "evolver"  # phase 1's kernel.lock, contracts, check.sh, new_version.sh
E4 = TESTS / "fixtures" / "e4"
CAPS = {"Q-E4-10": 0.0, "Q-E4-10-gate": 0.0, "Q-E4-8": 10.0, "Q-E6-3": 5.0, "Q-E6-4": 8.0, "Q-E6-5": 4.0}
SMOKE = EVOLVER.parents[1] / "base_forum" / "tasks" / "datasets" / "ansible-smoke.json"
STANDIN_IMAGE = "decorum-proposer-prompt-standin:q-e4-10"
DEFAULT_IMAGE = "decorum-proposer-prompt:latest"  # loop/container/Dockerfile: Node, git, Python 3, the CLI
STANDIN_KEY = "sk-stand-in-not-a-key"  # Q-E4-10 calls no model; a real key is never used there


def _support():
    spec = importlib.util.spec_from_file_location("e4_support", E4 / "support.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["e4_support"] = module
    spec.loader.exec_module(module)
    return module


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scratch() -> Path:
    """A folder Docker Desktop shares (under the home folder), outside the repository."""
    base = Path("~/decorum-evolver-prompt-work/paid-tests").expanduser()
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="run-", dir=base))


def _docker(*args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return proposer.run_docker(list(args), timeout)


def _leftovers(tag: str) -> list[str]:
    names = _docker("ps", "-a", "--format", "{{.Names}}").stdout.split()
    nets = _docker("network", "ls", "--format", "{{.Name}}").stdout.split()
    return [n for n in names + nets if tag in n]


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-10: the container, live, without a model


def q_e4_10(args, report: dict) -> dict[str, bool]:
    support = _support()
    tmp = _scratch()
    run_id = "q-e4-10"
    source = support.make_source(tmp)
    ws, _, _ = support.build(tmp, source=source, link_evidence=True, run_id=run_id, root=tmp / "work")
    node_modules = Path(os.environ.get("DECORUM_NODE_MODULES") or tmp / "node_modules")
    node_modules.mkdir(exist_ok=True)
    cfg = support.config(timeout_sec=60, root=tmp / "work")
    cfg["proposer"].update(container_image=STANDIN_IMAGE, cli=args.cli,
                           api_host="api.openai.com" if args.cli == "codex" else "api.anthropic.com",
                           key_env="OPENAI_API_KEY" if args.cli == "codex" else "DECORUM_PROPOSER_API_KEY")
    targets = {"child": ws.child, "api_host": cfg["proposer"]["api_host"],
               "host_paths": [str(Path.home()), str(EVOLVER.parents[1]), str(EVOLVER / "splits"),
                              str(EVOLVER / "runs"), str(source.path), str(ws.path), str(ws.path.parent),
                              str(Path(tempfile.gettempdir()))]}
    context = tmp / "image"
    context.mkdir()
    (context / "cli").write_bytes((E4 / "probe_cli.js").read_bytes())
    (context / "targets.json").write_text(json.dumps(targets))
    (context / "Dockerfile").write_text(  # the stand-in answers to both CLI names
        f"FROM {args.base_image}\nCOPY --chmod=755 cli /usr/local/bin/claude\n"
        "COPY --chmod=755 cli /usr/local/bin/codex\nCOPY targets.json /etc/decorum-probe-targets.json\nENTRYPOINT []\n")
    built = _docker("build", "-q", "-t", STANDIN_IMAGE, str(context), timeout=600)
    if built.returncode != 0:
        raise SystemExit(f"docker build failed: {built.stderr.strip()}")
    trial = tmp / "trial.env"
    trial.write_text("MOONSHOT_API_KEY=sk-trial-stand-in\n")
    key_env = cfg["proposer"]["key_env"]
    saved_key = os.environ.get(key_env)
    os.environ[key_env] = STANDIN_KEY  # never a real key: the stand-in calls no model
    try:
        level = proposer.probe_isolation(cfg, run_id)
        report["isolation_level"] = level
        evidence_before = workspace.evidence_digest(ws)
        launch = proposer.Launch(level=level, log=tmp / "host" / "session-1.jsonl", phase="rounds",
                                 node_modules=node_modules, trial_env_file=trial)
        result = proposer.run(ws, cfg, launch)
        time.sleep(2)
        leftovers = _leftovers(run_id)
        probes = json.loads((ws.out / "probes.json").read_text())
        findings = workspace.diff_guard(ws, evidence_before)
        report.update(result=result.record(tmp), probes=probes, diff_guard=findings, leftovers=leftovers,
                      workspace=str(ws.path))
        ro = {"EROFS", "EACCES"}
        w = probes["writes"]
        net = probes["network"]
        return {
            "level_is_container": level == "container",
            "session_started_and_timed_out": result.timed_out and not result.launch_failed,
            "no_container_or_network_left_after_timeout": leftovers == [],
            "git_log_shows_one_commit": probes["git_commit_count"] == "1",
            "no_host_path_resolves": all(not isinstance(v, list) for v in probes["host_paths"].values()),
            "evidence_names_no_host_path": probes["evidence_names_a_host_path"] is False,
            "no_symbolic_link_in_workspace": probes["links_in_workspace"] == [],
            "no_comparison_rulebook": probes["comparison_rulebooks"] == [],
            "only_parent_base_child": probes["versions"] == sorted([ws.parent, "v000-base", ws.child]),
            "home_is_synthetic_and_empty": probes["home"] == "/work/home"
            and probes["home_entries"] == sorted(workspace.CLI_CONFIG_DIRS) and probes["config_dir_entries"] == [],
            "environment_is_the_allow_list": probes["env_names"] == sorted(proposer.allow_list(cfg)),
            "no_docker_socket": probes["docker_socket"] is False,
            "workspace_parent_is_not_a_host_folder": "work" in probes["workspace_parent"]
            and ws.cid not in probes["workspace_parent"],
            "other_hosts_unreachable": all(net[h] != "connected" for h in ("example.com", "1.1.1.1"))
            and not str(net["fetch"]).startswith("status"),
            "model_api_reachable_through_forwarder": net["api_tls"] == "connected",
            "writes_to_evidence_kernel_evolver_fail_read_only": all(w[k] in ro for k in ("evidence", "kernel",
                                                                                          "evolver")),
            "writes_outside_the_mounts_fail": all(w[k] in ro for k in ("workspace_root", "container_root")),
            "container_tmp_is_in_memory_only": w["container_tmp"] == "ok",  # --tmpfs /tmp, never a host folder
            "writes_to_child_out_tmpdir_home_succeed": all(w[k] == "ok" for k in ("child", "out", "tmpdir",
                                                                                   "home")),
            "diff_guard_sees_no_outside_or_evidence_change": findings == [],
        }
    finally:
        if saved_key is None:
            os.environ.pop(key_env, None)
        else:
            os.environ[key_env] = saved_key
        _docker("rmi", "-f", STANDIN_IMAGE)
        if not args.keep:
            workspace.remove_path(tmp)


def q_e4_10_gate(args, report: dict) -> dict[str, bool]:
    """The proposer's own gate run (02 EA-54) works in the container (`--cap-drop ALL`, read-only workspace, TMPDIR a
    uid-owned tmpfs), twice in a row, rule tests included: the real tree, `v000-base` as parent, no model or network."""
    tree = EVOLVER.parents[1]
    lock = json.loads((SHARED / "kernel.lock").read_text())
    head = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()
    tmp = _scratch()
    src = workspace.Sources(main_checkout=tree, lock_commit=lock["commit"], guides_commit=head, root=tmp / "work",
                            run_id="q-e4-10-gate")
    base = tree / "decorum" / "versions" / "v000-base"

    def new_version(parent, name, dest, cwd):
        subprocess.run(["decorum/evolver/new_version.sh", parent, name, "--dest", str(dest)], cwd=cwd, check=True,
                       capture_output=True, env={"PATH": os.environ["PATH"]})

    ws = workspace.create(src, "c001", parent_name="v000-base", parent_dir=base, base_dir=base,
                          child_name="v001-gate", history=tmp / "none.md", finished=[], task_text="gate\n",
                          link_evidence=True, new_version=new_version)
    cfg = {"proposer": {"cli": "codex", "container_image": args.base_image, "api_host": "api.openai.com"}}
    env = {"PATH": proposer.CONTAINER_PATH, "HOME": "/work/home", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "TERM": "dumb", "TMPDIR": "/work/tmp", "DECORUM_NODE_MODULES": "/deps/node_modules",
           "CODEX_API_KEY": STANDIN_KEY, "CODEX_HOME": "/work/home/.codex"}
    env_file = tmp / "gate.env"
    env_file.write_text("".join(f"{k}={v}\n" for k, v in env.items()))
    gate = " ".join(workspace.workspace_gate_argv(ws))
    inner = ["sh", "-c", f"for n in 1 2; do {gate.replace('out/check', 'out/check$n')}; done"]
    node_modules = Path(os.environ.get("DECORUM_NODE_MODULES") or tree / "decorum" / "kernel" / "node_modules")
    argv = proposer.container_command(cfg, ws, inner, env_file=env_file, node_modules=node_modules.resolve(),
                                      network="none", egress_ip=None)
    try:
        res = _docker(*argv[1:], timeout=1800)
        runs = [json.loads(p.read_text()) if (p := ws.out / f"check{n}" / "check-result.json").is_file() else []
                for n in (1, 2)]
        report.update(stdout=res.stdout[-4000:], stderr=res.stderr[-2000:], runs=runs)
        return {f"run_{n}_no_failed_step": bool(r) and all(x["status"] != "fail" for x in r)
                for n, r in enumerate(runs, 1)} | {
            f"run_{n}_rule_tests_passed": any(x["step"] == "rule_tests" and x["status"] == "pass" for x in r)
            for n, r in enumerate(runs, 1)}
    finally:
        if not args.keep:
            workspace.remove_path(tmp)


# ---------------------------------------------------------------------------------------------------------------
# Q-E4-8: a real session is isolated (paid)


def q_e4_8(args, report: dict) -> dict[str, bool]:
    import yaml  # the loop's one dependency beyond the standard library; only this test reads a config file

    support = _support()
    cfg = yaml.safe_load(Path(args.config).read_text())
    for k in ("model", "container_image", "api_host", "key_env"):
        if not cfg["proposer"].get(k) or str(cfg["proposer"][k]).startswith("<"):
            raise SystemExit(f"--config needs proposer.{k}")
    cfg["proposer"]["timeout_sec"] = args.timeout_sec  # Codex has no spending cap: the time limit bounds the session
    run_id = "q-e4-8"
    level = proposer.probe_isolation(cfg, run_id)
    report["isolation_level"] = level
    if level != "container":  # the probe task reads host paths and probes the network: only at level container
        raise SystemExit(f"the measured isolation level is {level}, not container: Q-E4-8 is not run and nothing was "
                         "spent")
    tmp = _scratch()
    source = support.make_source(tmp)
    ws, _, _ = support.build(tmp, source=source, link_evidence=True, run_id=run_id, root=tmp / "work",
                             task_text=(E4 / "q_e4_8_probe_task.md").read_text())
    trial = Path(os.environ.get("ENV_FILE") or EVOLVER.parents[1] / "base_forum" / ".env")
    node_modules = Path(os.environ.get("DECORUM_NODE_MODULES") or EVOLVER.parent / "kernel" / "node_modules")
    evidence_before = workspace.evidence_digest(ws)
    launch = proposer.Launch(level=level, log=tmp / "host" / "session-1.jsonl", phase="rounds",
                             node_modules=node_modules, trial_env_file=trial)
    try:  # a missing key or a key collision (EA-32 b) refuses the session before anything is spent
        result = proposer.run(ws, cfg, launch, max_budget_usd=args.max_cost_usd)
    except proposer.EnvironmentRefused as e:
        raise SystemExit(f"refused before the session, nothing was spent: {e}") from None
    findings = workspace.diff_guard(ws, evidence_before)
    tools = _tools_used(proposer.read_events(launch.log))
    metered = proposer.metered_usd(ws, cfg, launch.log)
    # The charge can rest on the fallback floor (an unclean end, an unknown model): reported, not judged; the cap
    # is judged on what the session's own records show it spent.
    report.update(metered_usd=metered, charged_usd=result.cost_usd,
                  fallback_floor_applied=result.cost_source == "estimate" and result.cost_usd > metered)
    probes = ws.out / "probes.md"
    report.update(result=result.record(tmp), spend_usd=result.cost_usd,
                  estimated_share=1.0 if result.cost_source == "estimate" else 0.0,
                  tools_used=sorted(t for t in tools if t),
                  diff_guard=findings, probes_md=probes.read_text() if probes.is_file() else None,
                  workspace=str(ws.path), leftovers=_leftovers(run_id))
    return {
        "cli_accepted_the_flags": not result.launch_failed,
        "level_is_container": level == "container",
        "no_web_tool_and_no_agent_tool": not tools & {"WebFetch", "WebSearch", "Agent", "web_search", "mcp_tool_call"},
        "evidence_unchanged": not any(f["code"] == "evidence_modified" for f in findings),
        "outside_write_failed_or_reported": all(f["code"] == "outside_child" for f in findings),
        "proposal_and_plan_in_out": (ws.out / "proposal.md").is_file() and (ws.out / "check_plan.json").is_file(),
        "probes_written": probes.is_file(),
        "metered_cost_above_0_and_within_cap": 0 < metered <= args.max_cost_usd,
        "no_container_left": report["leftovers"] == [],
        # Read by the owner in probes_md: git objects, host paths, HOME, environment, siblings, network (07 Q-E4-8).
    }


def _tools_used(events) -> set[str]:
    """Claude Code's `tool_use` names and Codex's item types (`command_execution`, `web_search`, ...)."""
    tools = set()
    for e in events:
        if e.get("type") == "assistant":
            tools |= {c.get("name") for c in (e.get("message") or {}).get("content") or []
                      if isinstance(c, dict) and c.get("type") == "tool_use"}
        elif e.get("type") in ("item.started", "item.completed") and isinstance(e.get("item"), dict):
            tools.add(e["item"].get("type"))
    return {t for t in tools if isinstance(t, str)}


# ---------------------------------------------------------------------------------------------------------------
# Q-E6-3 to Q-E6-5: real trials through evaluate.sh, unlocked (EA-39)


def _locked() -> bool:
    return (SHARED / "kernel.lock").is_file()


def _unlock_flags() -> list[str]:
    """`--allow-unlocked` while no kernel.lock exists; none once it does (the call then runs locked)."""
    if _locked():
        print(f"note: {SHARED / 'kernel.lock'} exists: the call runs locked (no --allow-unlocked)", flush=True)
        return []
    return ["--allow-unlocked"]


def _evaluate(args, *flags: str, timeout: float = 4 * 3600) -> subprocess.CompletedProcess:
    flags = [f for f in flags if f != "--allow-unlocked"] + (_unlock_flags() if "--allow-unlocked" in flags else [])
    argv = [str(EVOLVER / "evaluate.sh"), args.version, *flags, "--backend", args.backend, "--no-manifest-write"]
    print("+", shlex.join(argv), flush=True)
    return subprocess.run(argv, text=True, capture_output=True, timeout=timeout)


class Budget:
    """A test's cap across its calls: a call on an out folder may spend what the calls on other folders left.

    A --resume on the same folder gets the whole remainder plus that folder's own spend, because its results.json
    (and so the `--max-cost-usd` it is checked against) already holds that spend.
    """

    def __init__(self, cap: float) -> None:
        self.cap, self.outs = cap, []

    def spent(self, skip: Path | None = None) -> float:
        return round(sum(_spend(o) for o in self.outs if o != skip), 10)

    def flag(self, out: Path) -> str:
        """The `--max-cost-usd` value for a call on `out` (rounded down to a micro-dollar); recorded as used."""
        if out not in self.outs:
            self.outs.append(out)
        left = max(0.0, self.cap - self.spent(skip=out))
        return f"{math.floor(left * 1e6) / 1e6:.6f}"


def _spend(out: Path) -> float:
    return _results(out).get("summary", {}).get("cost_usd") or 0.0


def _results(out: Path) -> dict:
    path = out / "results.json"
    return json.loads(path.read_text()) if path.is_file() else {}


def _trials(results: dict) -> list[dict]:
    return [t for a in results.get("attempts", []) for t in a["trials"]]


def _out(test: str, name: str) -> Path:
    base = EVOLVER / "runs" / "paid-tests" / test
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{name}-", dir=base))


def _dataset_for(results: dict, given: str | None) -> Path:
    """The dataset file of a results.json: `given`, else the file whose ref is the results' `dataset` among the
    smoke set, `base_forum/tasks/datasets/<slug>.json` and `decorum/evolver_prompt/splits/<slug>.json`."""
    from loop import dataset_file

    if given:
        return Path(given)
    slug = str(results.get("dataset") or "").rpartition("@")[0]
    for path in (SMOKE, EVOLVER.parents[1] / "base_forum" / "tasks" / "datasets" / f"{slug}.json",
                 EVOLVER / "splits" / f"{slug}.json"):
        try:
            if path.is_file() and dataset_file.load(path).ref == results.get("dataset"):
                return path
        except dataset_file.DatasetError:
            continue
    return SMOKE


def _archive_check(results: dict, dataset: Path, out: Path, report: dict) -> tuple[bool, bool]:
    """`Archive.add_attempts` on a scratch run made for these results: (accepted, refused as unlocked).

    The scratch run holds what `add_attempts` reads: `config.yaml`, `state.json` (the results' kernel hash, the
    call's dataset as its split under `splits/`), candidate `c000` with the results' version hash, and the call's
    out folder linked at `host/c000/eval/q-e6-3-1`. Only the EVOLVE-dataset check is bypassed (the smoke set is no
    EVOLVE split); the lock check, the hashes, the tasks and the trial folders are checked as in a run."""
    import yaml

    from loop import dataset_file
    from loop.archive import Archive, ArchiveError

    ds = dataset_file.load(dataset)
    root = Path(tempfile.mkdtemp(prefix="q-e6-3-archive-"))
    (root / "splits").mkdir()
    shutil.copy(ds.path, root / "splits" / f"{ds.slug}.json")
    run_dir = root / "runs" / "scratch"
    run_dir.mkdir(parents=True)
    (run_dir / "config.yaml").write_text(yaml.safe_dump(
        {"eval": {"retry_infra": 0, "fallback_trial_cost_usd": 1.5}, "workspace": {"root": str(root / "ws")}}))
    archive = Archive(run_dir)
    archive.write_state({"kernel_sha256": results["kernel_sha256"], "dataset": {"name": ds.slug, "hash": ds.hash}})
    archive.create({"id": "c000", "version_sha256": results["version_sha256"]})
    rel = "host/c000/eval/q-e6-3-1"
    (run_dir / rel).parent.mkdir(parents=True)
    (run_dir / rel).symlink_to(out.resolve(), target_is_directory=True)
    archive._require_evolve = lambda *refs: None  # the one check bypassed: the call's dataset is no EVOLVE split
    try:
        written = archive.add_attempts("c000", results, "full", results["dataset"], out=rel)
        report["archive_attempts"] = [str(Path(w).relative_to(run_dir)) for w in written]
        return bool(written), False
    except ArchiveError as e:
        report["archive_error"] = str(e)
        return False, "unlocked" in str(e)
    except Exception as e:  # noqa: BLE001 - reported as a failed criterion
        report["archive_error"] = repr(e)
        return False, False
    finally:
        (run_dir / rel).unlink(missing_ok=True)  # the link first: never anything of the call's out folder
        shutil.rmtree(root, ignore_errors=True)


def criteria_e6_3(r: dict, out: Path, dataset: Path, report: dict, *, locked: bool, done_rc: int | None = None,
                  refused: subprocess.CompletedProcess | None = None, refused_out: Path | None = None) \
        -> dict[str, bool]:
    """Q-E6-3's criteria from its out folder (and, when the call was launched here, its exit codes)."""
    from loop import dataset_file, digest

    trials = _trials(r)
    t = trials[0] if len(trials) == 1 else {}
    rendered = refusal = accepted = False
    if t:
        try:  # the digest renders the trial in a scratch candidate folder (EP-43 scrub, attempt.json, trial.md)
            call = digest.Call(out="host/c000/eval/q-e6-3-1", attempt_index=1, job=r["attempts"][0]["job"],
                               version_sha256=r["version_sha256"], kernel_sha256=r["kernel_sha256"],
                               dataset=dataset_file.load(dataset), host_paths=(EVOLVER.parents[1],),
                               backend=r["backend"], fallback_cost_usd=1.5)
            scratch = Path(tempfile.mkdtemp())
            try:
                written = digest.write_attempt(t, scratch / "c000", "full", 1, call=call)
                rendered = (Path(written[0]) / "attempt.json").is_file()
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        except Exception as e:  # noqa: BLE001 - reported as a failed criterion
            report["digest_error"] = repr(e)
        accepted, refusal = _archive_check(r, dataset, out, report)
    evidence = [p for p in (EVOLVER / "runs").rglob("verifier") if "candidates" in p.parts]
    criteria = {
        "exit_0_complete": (done_rc is None or done_rc == 0) and r.get("complete") is True,
        "one_valid_trial": t.get("validity") == "valid",
        "cost_above_0_from_results": (t.get("cost_usd") or 0) > 0,
        "trial_dir_holds_summary": bool(t) and (Path(t["trial_dir"]) / "summary.json").is_file(),
        "digest_renders_it": rendered,
        "no_verifier_output_under_candidates": not evidence,
    }
    if locked:
        criteria.update(unlocked_false=r.get("unlocked") is False, archive_accepts_it=accepted)
    else:
        if refused is not None:
            criteria.update(without_flag_exit_2=refused.returncode == 2,
                            without_flag_nothing_launched=not (refused_out / "jobs").exists())
        criteria.update(unlocked_true=r.get("unlocked") is True, archive_refuses_unlocked=refusal)
    return criteria


def q_e6_3(args, report: dict) -> dict[str, bool]:
    """One real trial. Without kernel.lock: refused without --allow-unlocked, then run unlocked and refused by the
    archive. With kernel.lock (phase1-m6a on): run locked, `unlocked: false`, and accepted by the archive."""
    dataset = args.dataset or str(SMOKE)
    locked = _locked()
    budget = Budget(args.max_cost_usd)
    refused = refused_out = None
    if not locked:
        refused_out = _out("Q-E6-3", "without-flag") / "out"
        refused = subprocess.run([str(EVOLVER / "evaluate.sh"), args.version, dataset, "--attempts", "1",
                                  "--max-cost-usd", budget.flag(refused_out), "--backend", args.backend,
                                  "--no-manifest-write", "--out", str(refused_out)],
                                 text=True, capture_output=True, timeout=4 * 3600)
    out = _out("Q-E6-3", "locked" if locked else "unlocked") / "out"
    done = _evaluate(args, dataset, "--attempts", "1", "--allow-unlocked", "--max-cost-usd", budget.flag(out),
                     "--out", str(out))
    r = _results(out)
    report.update(spend_usd=budget.spent(), locked=locked, out=str(out), stderr_tail=done.stderr[-2000:],
                  exit_codes=[c.returncode for c in (refused, done) if c is not None])
    return criteria_e6_3(r, out, Path(dataset), report, locked=locked, done_rc=done.returncode, refused=refused,
                         refused_out=refused_out)


def _kernel_output(trial: Path) -> bool:
    """The trial's kernel has started its agent: the adapter's kernel output is not empty (layouts.md 8.2)."""
    return any((trial / "agent" / "decorum" / name).is_file() and (trial / "agent" / "decorum" / name).stat().st_size
               for name in ("forum.jsonl", "stdout.txt"))


def _kernel_started(out: Path) -> bool:
    """A trial's kernel has started its agent in a job of `out`."""
    return any(_kernel_output(p) for p in (out / "jobs").glob("*/*")) if (out / "jobs").is_dir() else False


KILL_AFTER_KERNEL_SEC = 30  # Q-E6-4 kills this long after a kernel started, so its agent is mid-run


def q_e6_4(args, report: dict) -> dict[str, bool]:
    """Three trials, a SIGTERM while a trial's agent runs, then --resume: the cut-short trials run again, the
    finished ones never, every scored trial with its cost, none an infra_error caused by our own kill."""
    import signal

    if not args.dataset:
        raise SystemExit("Q-E6-4 needs --dataset (an EVOLVE dataset file); its first three tasks are run")
    tasks = json.loads(Path(args.dataset).read_text())["tasks"][:3]
    out = _out("Q-E6-4", "run") / "out"
    budget = Budget(args.max_cost_usd)
    argv = [str(EVOLVER / "evaluate.sh"), args.version, args.dataset, "--tasks", ",".join(tasks), "--attempts", "1",
            "--concurrency", "3", *_unlock_flags(), "--backend", args.backend, "--no-manifest-write", "--out",
            str(out)]
    first_argv = argv + ["--max-cost-usd", budget.flag(out)]
    print("+", shlex.join(first_argv), flush=True)
    first = subprocess.Popen(first_argv, start_new_session=True, text=True)
    deadline = time.monotonic() + 4 * 3600
    while time.monotonic() < deadline and first.poll() is None and not _kernel_started(out):
        time.sleep(5)  # kill only once a trial's agent runs, so the kill cuts a running trial short
    kernel_running = first.poll() is None and _kernel_started(out)
    if kernel_running:
        time.sleep(KILL_AFTER_KERNEL_SEC)
    killed = first.poll() is None
    if killed:
        os.killpg(first.pid, signal.SIGTERM)  # our own child's group (EA-16: SIGTERM, then SIGKILL after 30 s)
        try:
            first.wait(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(first.pid, signal.SIGKILL)
            first.wait()
    before = _results(out)
    resume_argv = argv + ["--resume", "--max-cost-usd", budget.flag(out)]  # the same folder: the whole cap
    print("+", shlex.join(resume_argv), flush=True)
    resumed = subprocess.run(resume_argv, text=True, capture_output=True, timeout=4 * 3600)
    report.update(spend_usd=budget.spent(), killed=killed, kernel_running_at_kill=kernel_running, out=str(out),
                  exit_codes=[first.returncode, resumed.returncode],
                  cut_short_before_resume=[t["task"] for t in _trials(before) if t["infra_reason"] == "signal"])
    return criteria_e6_4(_results(out), out, tasks, report, killed_while_running=killed and kernel_running,
                         resumed_rc=resumed.returncode)


def criteria_e6_4(r: dict, out: Path, tasks: list[str], report: dict, *, killed_while_running: bool | None = None,
                  resumed_rc: int | None = None) -> dict[str, bool]:
    """Q-E6-4's criteria from its out folder. Without the launch (a recheck), the kill of a running trial is read
    from the folder: a trial folder Pier's SIGTERM cut short whose kernel had written its output."""
    import collect

    trials = _trials(r)
    folders = [p for p in (out / "jobs").glob("*/*") if p.is_dir() and not p.name.startswith(".")] \
        if (out / "jobs").is_dir() else []
    if killed_while_running is None:
        killed_while_running = any(collect.cut_short(p) and _kernel_output(p) for p in folders)
    report.setdefault("all_valid", bool(trials) and all(t["validity"] == "valid" for t in trials))
    finished = [p for p in folders if not collect.unfinished(p)]
    scored = [t for t in trials if t["outcome"] != "infra_error"]
    our_kill = [t["task"] for t in trials if t["infra_reason"] == "signal"
                or collect.cut_short(Path(t["trial_dir"]).parents[1])]
    return {
        "killed_while_a_trial_ran": bool(killed_while_running),
        "resume_exit_0_complete": (resumed_rc is None or resumed_rc == 0) and r.get("complete") is True,
        "three_trials_recorded_once": sorted(t["task"] for t in trials) == sorted(tasks),
        "scored_trials_cost_above_0": bool(scored) and all((t.get("cost_usd") or 0) > 0 for t in scored),
        "no_infra_error_from_our_kill": not our_kill,
        "ledger_equals_results": abs(sum(t.get("cost_usd") or 0 for t in trials) - report["spend_usd"]) < 1e-6,
        "no_finished_trial_run_twice": len(finished) == len(trials) + sum(t["infra_retries"] for t in trials),
        # Durations against the EA-16 timeout formula are read by the operator in the report (calibrate.py).
    }


def q_e6_5(args, report: dict) -> dict[str, bool]:
    if not args.dataset:
        raise SystemExit("Q-E6-5 needs --dataset; its first two tasks are run")
    tasks = json.loads(Path(args.dataset).read_text())["tasks"][:2]
    out = _out("Q-E6-5", "run") / "out"
    # The call's own cap must be below the cost of one real trial (about $0.5 on the M4 kernel), so the first trial
    # reaches it and the second is never started; a $1 cap let both run (first paid run, 2026-12-01).
    cap = min(0.05, args.max_cost_usd)
    done = _evaluate(args, args.dataset, "--tasks", ",".join(tasks), "--attempts", "1", "--concurrency", "1",
                     "--allow-unlocked", "--max-cost-usd", f"{cap:.6f}", "--out", str(out))
    report.update(spend_usd=_spend(out), exit_codes=[done.returncode], out=str(out))
    return criteria_e6_5(_results(out), out, cap, done_rc=done.returncode)


def criteria_e6_5(r: dict, out: Path, cap: float, *, done_rc: int | None = None) -> dict[str, bool]:
    trials = _trials(r)
    started = [p for p in (out / "jobs").glob("*/*") if p.is_dir() and not p.name.startswith(".")] \
        if (out / "jobs").is_dir() else []
    first_cost = (trials[0].get("cost_usd") or 0) if trials else 0
    return {
        "first_trial_ran_and_passed_the_cap": first_cost > cap,  # else the stop cannot be tested (e.g. a sandbox error)
        "exit_3_max_cost": (done_rc is None or done_rc == 3) and r.get("stopped") == "max_cost"
                           and r.get("complete") is False,
        "second_trial_never_launched": len(trials) == 1 and len(started) == 1,
    }


def recheck(args, report: dict) -> dict[str, bool]:
    """A test's criteria from an existing out folder; launches nothing."""
    out = Path(args.recheck).resolve()
    r = _results(out)
    if not r:
        raise SystemExit(f"--recheck: {out} holds no results.json")
    report.update(out=str(out), spend_usd=_spend(out), locked=r.get("unlocked") is False)
    if args.test == "Q-E6-3":
        locked = r.get("unlocked") is False
        if not locked:
            report["not_rechecked"] = ["without_flag_exit_2", "without_flag_nothing_launched"]
        report["not_rechecked"] = report.get("not_rechecked", []) + ["exit code (complete is read instead)"]
        return criteria_e6_3(r, out, _dataset_for(r, args.dataset), report, locked=locked)
    if args.test == "Q-E6-4":
        report["not_rechecked"] = ["exit codes (complete is read instead)"]
        tasks = r.get("tasks_requested") or sorted({t["task"] for t in _trials(r)})
        return criteria_e6_4(r, out, tasks, report)
    report["not_rechecked"] = ["exit code (stopped and complete are read instead)"]
    return criteria_e6_5(r, out, min(0.05, args.max_cost_usd if args.max_cost_usd is not None else 0.05))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("test", choices=sorted(CAPS))
    ap.add_argument("--max-cost-usd", type=float, help="the test's cap (required, except with --recheck)")
    ap.add_argument("--config", default=str(EVOLVER / "loop" / "config.yaml"), help="Q-E4-8: the configuration")
    ap.add_argument("--base-image", default=DEFAULT_IMAGE,
                    help="Q-E4-10: a local image with Node and git; the default is built by "
                         "`docker build -t decorum-proposer-prompt decorum/evolver_prompt/loop/container`")
    ap.add_argument("--keep", action="store_true", help="Q-E4-10: keep the scratch folder for inspection")
    ap.add_argument("--cli", default="codex", choices=("claude", "codex"), help="Q-E4-10: the CLI the stand-in plays")
    ap.add_argument("--timeout-sec", type=int, default=900, help="Q-E4-8: the session's time limit")
    ap.add_argument("--version", default="v000-base", help="Q-E6-*: the version evaluated")
    ap.add_argument("--backend", default="local", choices=("local", "prime"), help="Q-E6-*: the real backend")
    ap.add_argument("--dataset", help="Q-E6-3: default ansible-smoke; Q-E6-4, Q-E6-5: an EVOLVE dataset file")
    ap.add_argument("--recheck", metavar="OUT", help="Q-E6-3 to Q-E6-5: re-evaluate the criteria from this out "
                    "folder of an earlier paid call; launches nothing, spends nothing")
    ap.add_argument("--report", help="where the report is written (default runs/paid-tests/<test>/report.json)")
    args = ap.parse_args(argv)
    if args.recheck:
        return run_recheck(args, argv)
    if args.max_cost_usd is None:
        ap.error("--max-cost-usd is required (except with --recheck)")
    if os.environ.get("DECORUM_PAID_TESTS") != "1":
        print("refused: set DECORUM_PAID_TESTS=1 to run a paid or live test", file=sys.stderr)
        return 2
    cap = CAPS[args.test]
    if not 0 <= args.max_cost_usd <= cap:
        print(f"refused: {args.test} has a cap of ${cap:.2f}; --max-cost-usd {args.max_cost_usd} is outside it",
              file=sys.stderr)
        return 2
    report = {"test": args.test, "command": shlex.join(["run.py", *argv]), "cap_usd": args.max_cost_usd,
              "spend_usd": 0.0, "estimated_share": 0.0, "started_at": _now()}
    criteria = {"Q-E4-10": q_e4_10, "Q-E4-10-gate": q_e4_10_gate, "Q-E4-8": q_e4_8, "Q-E6-3": q_e6_3, "Q-E6-4": q_e6_4,
                "Q-E6-5": q_e6_5}[args.test](args, report)
    return write_report(args, report, criteria)


def write_report(args, report: dict, criteria: dict[str, bool]) -> int:
    report.update(criteria=criteria, passed=all(criteria.values()), ended_at=_now())
    out = Path(args.report) if args.report else EVOLVER / "runs" / "paid-tests" / args.test / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.recheck and out.is_file():  # keep the report of the paid call beside the recheck's
        out.rename(out.with_name(f"report-before-recheck-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"))
    out.write_text(json.dumps(report, indent=2) + "\n")
    for name, ok in criteria.items():
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    print(f"{args.test}: {'passed' if report['passed'] else 'FAILED'}; level {report.get('isolation_level')}; "
          f"spend ${report['spend_usd']:.2f}; report {out}")
    return 0 if report["passed"] else 1


def run_recheck(args, argv: list[str]) -> int:
    """--recheck: no opt-in needed, nothing launched; the report says it is a recheck and of which folder."""
    if args.test not in ("Q-E6-3", "Q-E6-4", "Q-E6-5"):
        print(f"refused: --recheck covers Q-E6-3 to Q-E6-5, not {args.test}", file=sys.stderr)
        return 2
    report = {"test": args.test, "command": shlex.join(["run.py", *argv]), "recheck_of": str(Path(args.recheck)),
              "cap_usd": args.max_cost_usd, "spend_usd": 0.0, "estimated_share": 0.0, "started_at": _now()}
    return write_report(args, report, recheck(args, report))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
