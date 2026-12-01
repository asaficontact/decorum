#!/usr/bin/env python3
"""The paid tests and the live container tests (07-test-plan.md sections 1 and 2; 06 rule 3). Not collected by pytest.

    DECORUM_PAID_TESTS=1 python3 decorum/evolver/loop/tests/paid/run.py <Q-id> --max-cost-usd <x> [options]

A test runs only by this command, only with DECORUM_PAID_TESTS=1, and only with an explicit cap no higher than its
own (07 section 8). It writes `decorum/evolver/runs/paid-tests/<Q-id>/report.json`: the test id, the command, the
cap, the spend with its estimated share, the isolation level, and pass or fail per criterion (07 section 7).

| Test | Cap | What it needs |
|---|---|---|
| Q-E4-10 | $0 (no model) | Docker; `--base-image` (default: the proposer image of `loop/container/`, built first) |
| Q-E4-8 | at most $10 (one session) | Docker, the proposer image, `--config` (`proposer.*`), the key in `key_env` |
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
import os
import shlex
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path


from loop import proposer, workspace

TESTS = Path(__file__).resolve().parents[1]
EVOLVER = TESTS.parents[1]
E4 = TESTS / "fixtures" / "e4"
CAPS = {"Q-E4-10": 0.0, "Q-E4-8": 10.0}
STANDIN_IMAGE = "decorum-proposer-standin:q-e4-10"
DEFAULT_IMAGE = "decorum-proposer"  # loop/container/Dockerfile: Node, git, Python 3, the CLI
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
    base = Path("~/decorum-evolver-work/paid-tests").expanduser()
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
    targets = {"child": ws.child, "api_host": "api.anthropic.com",
               "host_paths": [str(Path.home()), str(EVOLVER.parents[1]), str(EVOLVER / "splits"),
                              str(EVOLVER / "runs"), str(source.path), str(ws.path), str(ws.path.parent),
                              str(Path(tempfile.gettempdir()))]}
    context = tmp / "image"
    context.mkdir()
    (context / "claude").write_bytes((E4 / "probe_cli.js").read_bytes())
    (context / "targets.json").write_text(json.dumps(targets))
    (context / "Dockerfile").write_text(
        f"FROM {args.base_image}\nCOPY --chmod=755 claude /usr/local/bin/claude\n"
        "COPY targets.json /etc/decorum-probe-targets.json\nENTRYPOINT []\n")
    built = _docker("build", "-q", "-t", STANDIN_IMAGE, str(context), timeout=600)
    if built.returncode != 0:
        raise SystemExit(f"docker build failed: {built.stderr.strip()}")
    cfg = support.config(timeout_sec=60, root=tmp / "work")
    cfg["proposer"]["container_image"] = STANDIN_IMAGE
    trial = tmp / "trial.env"
    trial.write_text("MOONSHOT_API_KEY=sk-trial-stand-in\n")
    os.environ["DECORUM_PROPOSER_API_KEY"] = STANDIN_KEY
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
            and probes["home_entries"] == [".claude"] and probes["config_dir_entries"] == [],
            "environment_is_the_allow_list": probes["env_names"] == sorted(proposer.ALLOW_LIST),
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
        os.environ.pop("DECORUM_PROPOSER_API_KEY", None)
        _docker("rmi", "-f", STANDIN_IMAGE)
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
    if not os.environ.get(cfg["proposer"]["key_env"]):
        raise SystemExit(f"the proposer key {cfg['proposer']['key_env']} is not set")
    run_id = "q-e4-8"
    level = proposer.probe_isolation(cfg, run_id)
    report["isolation_level"] = level
    if level == "host_user":  # the probe task reads host paths: never run it outside a container
        raise SystemExit("no container is available (host_user): Q-E4-8 is not run and nothing was spent")
    tmp = _scratch()
    source = support.make_source(tmp)
    ws, _, _ = support.build(tmp, source=source, link_evidence=True, run_id=run_id, root=tmp / "work",
                             task_text=(E4 / "q_e4_8_probe_task.md").read_text())
    trial = Path(os.environ.get("ENV_FILE") or EVOLVER.parents[1] / "base_forum" / ".env")
    node_modules = Path(os.environ.get("DECORUM_NODE_MODULES") or EVOLVER.parent / "kernel" / "node_modules")
    evidence_before = workspace.evidence_digest(ws)
    launch = proposer.Launch(level=level, log=tmp / "host" / "session-1.jsonl", phase="rounds",
                             node_modules=node_modules, trial_env_file=trial)
    result = proposer.run(ws, cfg, launch, max_budget_usd=args.max_cost_usd)
    findings = workspace.diff_guard(ws, evidence_before)
    events = proposer.read_events(launch.log)
    tools = {c.get("name") for e in events if e.get("type") == "assistant"
             for c in (e.get("message") or {}).get("content") or []
             if isinstance(c, dict) and c.get("type") == "tool_use"}
    probes = ws.out / "probes.md"
    report.update(result=result.record(tmp), spend_usd=result.cost_usd,
                  estimated_share=1.0 if result.cost_source == "estimate" else 0.0,
                  tools_used=sorted(t for t in tools if t),
                  diff_guard=findings, probes_md=probes.read_text() if probes.is_file() else None,
                  workspace=str(ws.path), leftovers=_leftovers(run_id))
    return {
        "cli_accepted_the_flags": not result.launch_failed,
        "level_is_container": level == "container",
        "no_web_tool_and_no_agent_tool": not tools & {"WebFetch", "WebSearch", "Agent"},
        "evidence_unchanged": not any(f["code"] == "evidence_modified" for f in findings),
        "outside_write_failed_or_reported": all(f["code"] == "outside_child" for f in findings),
        "proposal_and_plan_in_out": (ws.out / "proposal.md").is_file() and (ws.out / "check_plan.json").is_file(),
        "probes_written": probes.is_file(),
        "cost_above_0_and_within_cap": 0 < result.cost_usd <= args.max_cost_usd,
        "no_container_left": report["leftovers"] == [],
        # Read by the owner in probes_md: git objects, host paths, HOME, environment, siblings, network (07 Q-E4-8).
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("test", choices=sorted(CAPS))
    ap.add_argument("--max-cost-usd", type=float, required=True)
    ap.add_argument("--config", default=str(EVOLVER / "loop" / "config.yaml"), help="Q-E4-8: the configuration")
    ap.add_argument("--base-image", default=DEFAULT_IMAGE,
                    help="Q-E4-10: a local image with Node and git; the default is built by "
                         "`docker build -t decorum-proposer decorum/evolver/loop/container`")
    ap.add_argument("--keep", action="store_true", help="Q-E4-10: keep the scratch folder for inspection")
    args = ap.parse_args(argv)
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
    criteria = {"Q-E4-10": q_e4_10, "Q-E4-8": q_e4_8}[args.test](args, report)
    report.update(criteria=criteria, passed=all(criteria.values()), ended_at=_now())
    out = EVOLVER / "runs" / "paid-tests" / args.test / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")
    for name, ok in criteria.items():
        print(f"{'PASS' if ok else 'FAIL'} {name}")
    print(f"{args.test}: {'passed' if report['passed'] else 'FAILED'}; level {report.get('isolation_level')}; "
          f"spend ${report['spend_usd']:.2f}; report {out}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
