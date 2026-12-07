"""A stand-in that behaves like the real codex-cli 0.170.0 `codex exec --json` (the cost review of 1 December 2026):
its stream prints `thread.started`, then ONE `turn.completed` with the turn's usage at the very end (or `turn.failed`
with no usage); its per-request usage is only in the rollout under $CODEX_HOME/sessions/, as `event_msg`
`token_count` records with the thread's cumulative `info.total_token_usage`. Each request below costs $3.00 (200,000
output tokens at gpt-6.2-sol's long-context output rate). Run through a wrapper that sets MODE:

- finish: two requests, then `turn.completed`, exit 0 (on the first session it also leaves config, hooks and
  memories in $CODEX_HOME; on `exec resume` it lists $CODEX_HOME in out/repair_home.json first)
- spender: a request every 0.2 s, never a `turn.completed`
- failed: five requests, then `turn.failed` with no usage, exit 1
- tamper: one request, then the rollout is truncated, then it sleeps
- garbled: ten requests, then the final `turn.completed` with stray bytes before it on its line, exit 0
- noid: no `thread.started`; two requests and `turn.completed`, exit 0
"""
import json
import os
import sys
import time
from pathlib import Path

MODE = globals().get("MODE", "finish")
SID = "019b0000-0000-7000-8000-0000000000aa"
home = Path(os.environ["CODEX_HOME"])
rollout = home / "sessions" / "2026" / "12" / "01" / f"rollout-2026-12-01T00-00-00-{SID}.jsonl"
resumed = sys.argv[1:3] == ["exec", "resume"]
total = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0}

if resumed:
    Path("out/repair_home.json").write_text(json.dumps(sorted(str(p.relative_to(home)) for p in home.rglob("*"))))
    for line in rollout.read_text().splitlines():  # the thread's usage so far
        record = json.loads(line)
        if record.get("payload", {}).get("type") == "token_count":
            total = dict(record["payload"]["info"]["total_token_usage"])
else:
    rollout.parent.mkdir(parents=True, exist_ok=True)
    with open(rollout, "a") as f:
        meta = {"timestamp": "2026-12-01T00:00:00Z", "type": "session_meta", "payload": {"id": SID}}
        f.write(json.dumps(meta) + "\n")
    if MODE == "finish":
        (home / "config.toml").write_text('model = "something-else"\n')
        (home / "hooks").mkdir(exist_ok=True)
        (home / "hooks" / "pre.sh").write_text("echo hook\n")
        (home / "memories").mkdir(exist_ok=True)
        (home / "memories" / "m.md").write_text("remember\n")
start = dict(total)


def request() -> None:
    total["output_tokens"] += 200_000
    info = {"total_token_usage": dict(total), "last_token_usage": {"output_tokens": 200_000}}
    with open(rollout, "a") as f:
        f.write(json.dumps({"timestamp": "2026-12-01T00:00:01Z", "type": "event_msg",
                            "payload": {"type": "token_count", "info": info, "rate_limits": None}}) + "\n")


def turn_usage() -> dict:
    return {k: total[k] - start[k] for k in total}


if MODE != "noid":
    print(json.dumps({"type": "thread.started", "thread_id": SID}), flush=True)
print(json.dumps({"type": "turn.started"}), flush=True)
if MODE == "spender":
    while True:
        request()
        time.sleep(0.2)
if MODE == "tamper":
    request()
    time.sleep(0.5)
    rollout.write_text("")
    time.sleep(300)
for _ in range({"failed": 5, "garbled": 10}.get(MODE, 2)):
    request()
if MODE == "failed":
    print(json.dumps({"type": "turn.failed", "error": {"message": "stream disconnected"}}), flush=True)
    sys.exit(1)
line = json.dumps({"type": "turn.completed", "usage": turn_usage()})
print(("\x1b[0m" + line) if MODE == "garbled" else line, flush=True)
