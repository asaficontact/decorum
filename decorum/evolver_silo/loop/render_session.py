"""Render part of an agent session file as Markdown (04 section 8; EP-29 to EP-31).

    python3 render_session.py <path to sessions/<agent>/<agent>.jsonl> [--from L] [--to L] [--grep TEXT]
            [--max-chars 1500] [--out out/sessions/<name>.md]

Standard library only. The host copies this file to the root of a proposer workspace. It reads only the file it is
given and writes only under `out/` of the working directory. A session file is what Silo-Bench's bridge writes for
one agent of a team run (`src/decorum_bridge.py`), one JSON object per line: a `session` line, the agent's system
and user prompt (`message`, round 0), then per turn the model's reply (`message`, role assistant, with its token
usage and finish reason), each `tool_call` the engine read in it with its `tool_result`, a `blocked` line when a rule
or the wiring stopped the call, and `rule_error` or `error` lines. A reply followed by no `tool_call` is one the
engine could not read: the agent lost that turn. A line of any other shape is printed as clipped JSON. `clip` is
also the clip rule of `trial.md` (EP-22) and `split_lines` its line rule; `digest.py` imports both.

It imports nothing from the loop, so, run as a script, it only takes its own folder off `sys.path` (so a file
beside it, such as `loop/select.py`, never shadows the standard library) and adds no other folder: in a workspace
its folder is the workspace root, whose parent is outside the workspace.
"""

if __package__ in (None, ""):  # run as a script: nothing beside this file may shadow the standard library
    import os  # Python 3.11+ (required): os and sys are frozen and loaded at start-up, so neither is shadowed
    import sys

    _here = os.path.dirname(os.path.realpath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.realpath(p or ".") != _here]

import argparse
import json
import sys
from pathlib import Path

LABELS = {"session": "session", "tool_call": "tool call", "tool_result": "tool result", "blocked": "blocked",
          "rule_error": "rule error", "error": "error"}


def split_lines(text: str) -> list[str]:
    """The lines of a JSON-lines text, split on LF only: a JSON string may hold U+2028, U+2029 or U+0085 raw, and
    `str.splitlines` would split there and shift every line number after it."""
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def clip(text: str, limit: int) -> str:
    """EP-22: a text longer than `limit` keeps its first and last half-limit characters around a marker."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]} ... [{len(text) - 2 * half} chars cut] ... {text[len(text) - half:]}"


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _message(message: dict) -> tuple[str, str]:
    """A prompt or a reply: the role and the text; a reply's finish reason and token usage come first."""
    role, content = message.get("role"), message.get("content")
    text = content if isinstance(content, str) else _json(content)
    if role != "assistant":
        return str(role or "message"), text
    usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
    tokens = ", ".join(f"{name} {usage[name]}" for name in ("input", "output", "reasoning") if name in usage)
    return "assistant", f"(finish {message.get('finish_reason') or '-'} · tokens {tokens or '-'})\n\n{text}"


def _label_and_text(line: str) -> tuple[str, str]:
    """What heads a line's block (the round, when the line has one, and the kind of line) and the block's text."""
    try:
        obj = json.loads(line)
    except ValueError:
        return "raw", line
    if not isinstance(obj, dict):
        return "line", json.dumps(obj, ensure_ascii=False)
    kind = obj.get("type")
    label = LABELS.get(kind, kind) if isinstance(kind, str) else "line"
    if kind == "message" and isinstance(obj.get("message"), dict):
        label, text = _message(obj["message"])
    elif kind == "session":
        named = [f"{name} {obj[name]}" for name in ("agent", "provider", "model") if name in obj]
        text = " · ".join(named) or _json(obj)
    elif kind == "tool_call":
        text = f"{obj.get('tool')} {_json(obj.get('parameters'))}"
    elif kind == "tool_result":
        text = f"{obj.get('tool')} -> {_json(obj.get('result'))}"
    elif kind == "blocked":
        by = obj.get("by")
        text = f"by {', '.join(map(str, by)) if isinstance(by, list) else by}\n\n{obj.get('reason')}"
    elif kind == "rule_error":
        text = f"rule {obj.get('rule')}\n\n{obj.get('error')}"
    elif kind == "error":
        text = f"kind {obj.get('kind')} · status {obj.get('status')}\n\n{obj.get('error')}"
    else:
        text = json.dumps(obj, ensure_ascii=False)
    rnd = obj.get("round")
    return (f"round {rnd} · {label}" if type(rnd) is int else label), text


def render(lines: list[str], start: int, end: int, grep: str | None, max_chars: int) -> str:
    """One block per selected line (1-based, inclusive range), headed `### L<n> · round <r> · <kind>`; with `grep`,
    the lines holding the text and one line each side."""
    numbers = range(max(start, 1), min(end, len(lines)) + 1)
    if grep is not None:
        hits = {n for n in numbers if grep in lines[n - 1]}
        numbers = [n for n in numbers if hits & {n - 1, n, n + 1}]
    blocks = []
    for n in numbers:
        label, text = _label_and_text(lines[n - 1])
        blocks.append(f"### L{n} · {label}\n\n{clip(text, max_chars)}\n")
    return "\n".join(blocks)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="render_session.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("session", type=Path)
    ap.add_argument("--from", dest="start", type=int, default=1, metavar="L")
    ap.add_argument("--to", dest="end", type=int, default=None, metavar="L")
    ap.add_argument("--grep", default=None, metavar="TEXT")
    ap.add_argument("--max-chars", type=int, default=1500)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    if args.max_chars < 2:
        ap.error("--max-chars must be at least 2")
    out = None
    if args.out is not None:
        out = args.out.resolve()
        if not out.is_relative_to((Path.cwd() / "out").resolve()):
            print(f"render_session.py: --out must be under out/ of the working directory: {args.out}", file=sys.stderr)
            return 2
    try:
        lines = split_lines(args.session.read_bytes().decode("utf-8", errors="replace"))
    except OSError as e:
        print(f"render_session.py: cannot read {args.session}: {e.strerror}", file=sys.stderr)
        return 2
    text = render(lines, args.start, len(lines) if args.end is None else args.end, args.grep, args.max_chars)
    if out is None:
        sys.stdout.write(text)
    else:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
