"""The trial defaults are one setting in many places: openai/gpt-6-luna for manager and workers, both at medium
thinking. run_baseline.sh, run_prime.py, the Pier adapter, the viewer's New run form and the Evolver (explore's
DEFAULT_TRIALS, collect's LAUNCHER_DEFAULTS, the proposer's copy) must all agree. The Evolver's fake backend keeps
its fixtures' models (Kimi, max/high)."""
import ast
import inspect
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "base_forum" / "scripts"))
import run_prime as rp  # noqa: E402

MODEL, THINKING = "openai/gpt-6-luna", "medium"
LAUNCHER = {"AUTHORITY_MODEL": MODEL, "WORKER_MODEL": MODEL, "AUTHORITY_THINKING": THINKING, "WORKER_THINKING": THINKING}


def literal(path: Path, name: str):
    """The value of the module-level `name = <literal>` in `path`, read without importing it."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in {path}")


def test_run_baseline_defaults() -> None:
    text = (ROOT / "base_forum/scripts/run_baseline.sh").read_text(encoding="utf-8")
    found = dict(re.findall(r'^(AUTHORITY_MODEL|WORKER_MODEL|AUTHORITY_THINKING|WORKER_THINKING)="\$\{\1:-([^}]*)\}"$',
                            text, re.M))
    assert found == LAUNCHER
    for name, value in LAUNCHER.items():  # the usage text says the same
        assert re.search(rf"^#   {name} \[{re.escape(value)}\]", text, re.M), name


def test_run_prime_defaults() -> None:
    cfg = rp.agent_config({}, "v000-base", [])
    kw = cfg["kwargs"]
    assert (cfg["model_name"], kw["worker_model"], kw["authority_thinking"], kw["worker_thinking"]) == \
        (MODEL, MODEL, THINKING, THINKING)


def test_evolver_defaults_equal_the_launcher() -> None:
    evolver = ROOT / "decorum/evolver"
    assert literal(evolver / "collect.py", "LAUNCHER_DEFAULTS") == LAUNCHER
    assert literal(evolver / "loop/explore.py", "DEFAULT_TRIALS") == {
        "manager_model": MODEL, "worker_model": MODEL, "manager_thinking": THINKING, "worker_thinking": THINKING}
    assert literal(evolver / "loop/proposer.py", "TRIAL_MODEL_DEFAULTS") == {
        k: LAUNCHER[k] for k in ("AUTHORITY_MODEL", "WORKER_MODEL")}


def test_adapter_and_viewer_defaults() -> None:
    from decorum_pier.agent import EXTRA_MODELS, DecorumForum
    params = inspect.signature(DecorumForum.__init__).parameters
    assert params["authority_thinking"].default == params["worker_thinking"].default == THINKING
    assert MODEL in EXTRA_MODELS  # the adapter writes pi's models file for it
    js = (ROOT / "base_forum/viewer/static/newrun.js").read_text(encoding="utf-8")
    team = re.search(r"team: \{ mode: \"forum\", authority: \"([^\"]+)\", athink: \"([^\"]+)\", worker: \"([^\"]+)\", "
                     r"wthink: \"([^\"]+)\"", js)
    assert team and team.groups() == (MODEL, THINKING, MODEL, THINKING)
    assert f'id: "{MODEL}"' in js
    view = (ROOT / "base_forum/viewer/forum_view.py").read_text(encoding="utf-8")  # a body without thinking levels
    assert set(re.findall(r'body\.get\((?:name|"(?:authority|worker)_thinking"), "([^"]+)"\)', view)) == {THINKING}
