# base_forum — Decorum's base forum and its DeepSWE runner

The baseline Decorum compares evolved rulebooks against: an **authority agent** that manages a team of
**workers** through a **forum**. It turns the task into a requirement list, designs the team, opens threads and
assigns workers to them (one or several per thread, each with a persona and instructions it writes), follows and
verifies the work, and commits. A **typed rulebook** is enforced at every tool call. The base rulebook, `base-0`,
keeps the forum open and enforces three things: the authority manages and does not edit files itself, it runs
the task with a team of 3 to 6 workers, and the trial's limits. It runs on DeepSWE and on SWE-bench Pro V2.
The same runtime runs the conditions the forum is compared with: one agent alone, and two of EvoMAS's systems,
majority vote and peer review (see [EvoMAS's systems](#evomass-systems-majority-vote-and-peer-review)). Runs are
compared on **named datasets** (see [Named datasets and setups](#named-datasets-and-setups)).

```
base_forum/
  rulebooks/base-0.yaml     the minimal rulebook (every key typed; unknown keys are refused)
  (../decorum/kernel/)      the forum runtime, moved to decorum/kernel in phase 1 M1: Node 24 + pi (TypeScript run directly)
  pier_adapter/             decorum_pier: the Pier agents DecorumForum, DecorumSingle, DecorumVote, DecorumPeerReview
  scripts/run_baseline.sh   run N DeepSWE tasks with Pier + Docker
  scripts/summarize.py      one table per job, against the leaderboard's Kimi K3 reference
  scripts/retry_failed.py   run a job's failed tasks again, in the same job, keeping the failed attempts
  scripts/regrade.sh        grade a trial's patch by hand when Pier's verifier step fails
  scripts/watch.py          follow a running job live in the terminal
  scripts/datasets.py       named datasets and team setups: list, show, save, resolve
  tasks/datasets/           the named datasets, one JSON file each, shared through git
  tasks/setups/             the named team setups
  viewer/                   Forum Decorum, the viewer: runs, forums, team analysis and insights, live
  tasks/baseline-10.tsv     DeepSWE: the 10 baseline tasks, with Kimi K3 / K2.7-code reference pass rates
  tasks/swebenchpro-10.tsv  SWE-bench Pro V2: the 10 tasks the collaborators use, with Scale's 2025 per-task results
```

## How a trial runs

Pier starts the task's sandbox (no network except the model provider's API), uploads the runtime (`decorum/kernel`,
`decorum/prompts` and the version folder, `decorum/versions/v000-base` by default), and runs
`node /installed-agent/decorum/kernel/src/main.ts run --version-dir ...` with the task's instruction.

The image installer reuses existing system tools and installs only missing prerequisites. It checks that curl,
xz, git, ripgrep and fd run before the sandbox's network closes; existing tools are not requested for upgrade.
Alpine images use `apk` and the pinned Node musl build from Node.js's unofficial-builds project; other images use
the standard Node build. The Node runtime lives under `/opt/decorum`, alongside the task's existing Node version.

Inside, one Node process hosts every agent as a pi session:

1. **The authority** (`-m`, e.g. Kimi K3) gets the instruction, pi's coding tools, and the forum tools:
   `open_thread`, `assign_workers`, `post`, `read_thread`, `list_threads`, `wait`, `close_thread` (and
   `merge_worker` when the rulebook isolates workers). Its prompt (`decorum/kernel/src/prompts.ts`) makes it the manager:
   write a numbered requirement list in a "Plan" thread, design a team of usually 2 to 4 workers with one owner per
   requirement and per file, brief each one completely, manage through `wait` and posts, verify every requirement
   itself, then commit (or, for a benchmark that grades the working tree, leave the changes uncommitted). Under
   `authority: manager` its `write` and `edit` calls are refused, and under base-0 it must start between 3 and 6
   workers: if it tries to finish with fewer it is sent back with the reason.
2. **Workers** (`worker_model`, e.g. Kimi K2.7-code) are started only through `assign_workers(thread, workers[])`,
   each with a persona and instructions. They see their thread and what the authority wrote, not its conversation.
   They have pi's coding tools plus `post`, `read_thread`, `list_threads`, `wait`, `finish(summary, evidence?)`.
3. **Messages** reach an agent as `[forum]` messages between its tool calls (pi's steering queue), or wake it from
   `wait`. A finished worker resumes when the authority posts in its thread or a post names it (`@w1`). If the
   authority ends its turn while workers are working, it is woken when one posts or finishes.
4. **The rulebook** is enforced in pi's `tool_call` hook and in the forum tools; a refused call returns the reason
   to the agent and is logged in the forum. When the dollar budget or the wall clock runs out, every agent is
   stopped.
5. **The end**: when the authority ends its turn with no worker working, the runtime commits anything left
   uncommitted (DeepSWE grades `git diff base..HEAD`), writes `summary.json`, and Pier grades the patch in a
   clean container.

## EvoMAS's systems: majority vote and peer review

`MODE=vote` (Pier agent `DecorumVote`) and `MODE=peer-review` (`DecorumPeerReview`) run two systems of EvoMAS
(amazon-science/EvoMAS, `mas_pools/swebench/majority_vote.yaml` and `peer_review.yaml`) on this runtime, so they
differ from the forum only in how the team is organised. EvoMAS runs every system through one DAG executor, layer by
layer; `decorum/kernel/src/modes/evomas.ts` follows it:

| | layers | then |
|---|---|---|
| `vote` | `worker1`..`workerN` (coding) | the aggregator |
| `peer-review` | `creator1`..`creatorN` (coding), then `reviewer1`..`reviewerN`, then `reviser1`..`reviserN` | the aggregator |

`N` is `WORKERS` (default 5 for a vote, 6 for peer review, as in EvoMAS).

1. **Coding agents** (workers, creators) on `WORKER_MODEL` each get the instruction exactly as the single agent does,
   with pi's coding tools, each in its own git worktree branched from the task's base. At most `MAX_LIVE_WORKERS`
   work at once. Where the instruction names the checkout ("A code repository is available in the `/app`
   directory"), an agent's copy names its own worktree, and any tool call that touches the shared checkout is refused
   with that reason (rule `evomas.own_copy`). An agent's report is its patch: everything it changed (committed or
   not, new files included) against the base; one that changed nothing is reported as EvoMAS reports it:
   `Error: Agent creator3 execution failed: No output generated`.
2. **Readers** (reviewers and revisers on `WORKER_MODEL`, the aggregator on `AUTHORITY_MODEL` at
   `AUTHORITY_THINKING`) each get EvoMAS's prompt word for word: the task query (`Repository: ...`, `Instance ID:
   ...`, the instruction, and the instruction to answer with only a git diff), then `Context from other agents:` with
   every report made before its layer, in order, under `--- creator1 ---` and so on. Like EvoMAS's CodeAgents they may
   read the code (pi's `read`, `grep`, `find`, `ls`) but not change it or run anything. A reader's report is its
   whole answer. A layer's readers run all at once: in a peer review, reviewers read the creators' patches, revisers read
   those and the reviewers' answers, and the aggregator reads all 3N.
3. **The aggregator's answer** is cleaned as EvoMAS cleans it (`clean_swe_bench_output`: take a fenced diff, keep the
   source-file diff blocks, drop trailing prose) and applied to the checkout: `git apply`, then the same with every
   hunk header's line counts retaken from the hunk (`--recount`), then also accepting hunks with no context
   (`--unidiff-zero`), then also ignoring whitespace (`--ignore-whitespace -C1`), then `patch --fuzz=3 -l`. A way
   that applies anything other than the patch's own added and removed lines is undone and the next is tried. If the
   patch still does not apply, the aggregator is asked once more, with the error, for a corrected patch. If it fails,
   or answers with no diff, the trial has no patch.

**What EvoMAS's code does, and what its names suggest.** Nothing counts votes, and nothing asks a reviewer to review:
EvoMAS has review and revise prompt templates and its own peer-review routine, but its executor never calls that
routine and its agent runners ignore an agent's `prompt`, so on SWE-bench a reviewer, a reviser and the aggregator get
the same prompt and differ only in what they have seen. That is what is copied here, since it is what produced
EvoMAS's results.

**Where it differs from EvoMAS, on purpose.** EvoMAS ran SWE-bench agents one after another and showed each the
reports of the agents before it in its own layer (creator 6 saw five patches); here an agent sees only the layers
before its own, as EvoMAS's executor does elsewhere. EvoMAS's coding agents were SWE-agent, given the readers' task
query (whose "answer only with a diff" lines SWE-agent ignores: its patch is read from the checkout); here they are
the same pi agent as the forum's and the single agent's, given the plain instruction, since an agent that answered
with a diff instead of editing the code would leave no patch. EvoMAS captured a patch with `git diff HEAD`, which loses
new files; here they are kept. And because a trial has one budget, a share of the dollars and the wall clock is kept
for the read-only layers (`AGGREGATOR_RESERVE`, 0.15 for a vote, 0.45 for peer review, split equally between its
reviewers, revisers and aggregator): each layer is stopped when its share is spent, and what each agent has done so
far is its report. The aggregator keeps at least 15 minutes of the clock (at most 40% of it); when the reserve would
leave it less, the layers before it end proportionally sooner. 150 s before the clock ends the trial, a running
aggregator is told to answer now.

**Applying the aggregator's patch, and its one retry.** EvoMAS's aggregator types its whole patch out as text, and
graded it as the SWE-bench harness applies a prediction (`git apply`, `git apply --reject`, `patch --fuzz=5`). Kimi
K2.7 aggregators get the code right but often miscount a hunk's lines in its header, which `git apply` rejects as a
corrupt patch: in two 20-task runs (October 2026) 28 of 32 aggregator patches failed plain `git apply`, and 30 of the 32
apply here, each exactly as written. `patch --fuzz=5` is not used: on one task it applied a patch with lines
lost. The retry with git's error is not in EvoMAS either.

A trial also leaves `decorum/evomas/`: each coding agent's patch, each reader's prompt and answer, the aggregator's retry prompt and answer when it had one, and the final patch;
`summary.json`'s `evomas` has every report, layer by layer, and which earlier report, if any, the final patch is.

```bash
DATASET=collaborators-10 MODE=peer-review WORKERS=6 \
  AUTHORITY_MODEL=moonshotai/kimi-k2.7-code AUTHORITY_THINKING=high WORKER_MODEL=moonshotai/kimi-k2.7-code \
  base_forum/scripts/run_baseline.sh
```

## Named datasets and setups

A **dataset** is a named list of one benchmark's tasks, in `tasks/datasets/<name>.json`, committed so everyone runs
the same tasks under the same name: *Collaborator's 10*, *HARD-51*, *Baseline 10* (DeepSWE) and *Ansible smoke* (one
task every setup has solved, for a quick end-to-end check). A dataset never changes once saved; a changed list is a
new name. A run records the dataset it ran as `<name>@<hash>` (the hash is of the benchmark and the task ids), so runs
of the forum, the single agent, the majority vote and peer review on one dataset can be compared task by task.

- **Run on one:** New run → Tasks → **A dataset**, or `DATASET=<name> base_forum/scripts/run_baseline.sh` (it sets the
  tasks and the benchmark).
- **Save one:** choose tasks any way on the run sheet and **Save these tasks as a dataset…**; or on a run's page,
  **Save these tasks as a dataset…**; or `python3 base_forum/scripts/datasets.py save --name ... --from-job <job>`
  (or `--tasks ...`, `--tasks-file ...`). `datasets.py list` lists them.
- **Compare:** Insights → **Compare on a dataset**: one row per task, one column per run on it, passed or not and the
  cost. Runs from before datasets existed that ran exactly a dataset's tasks are included (marked ○).

A **setup** is a named team and its run settings (mode, models, thinking, workers, spend cap, tasks at once,
retries), in `tasks/setups/<name>.json`: New run → Team → **Saved setups** loads one, **Save this team as a setup…**
saves the one shown. Saving a dataset or a setup is off when starting runs is.

## The rulebook

| rule | base-0 | other values | enforced where |
|---|---|---|---|
| `visibility` | `all` | `participants` | `read_thread` |
| `posting` | `all` | `participants` | `post` |
| `workspace` | `shared` (one checkout) | `isolated` (a git worktree per worker, installed deps linked in) | `assign_workers`, `finish`, `merge_worker` |
| `closing` | `self` | `evidence` | `finish` |
| `authority` | `manager` (no write or edit for the authority) | `player` | the `tool_call` hook, forum mode only |
| `budget.usd_per_trial` | 10 | number or null | every tool call and every model response |
| `budget.max_live_workers` | 4 | integer | `assign_workers`, resuming a worker |
| `budget.max_workers_total` | 6 | integer or null | `assign_workers` |
| `budget.min_workers_total` | 3 | integer (0 = none) | when the authority tries to end the trial: sent back with the reason |
| `budget.wall_clock_sec` | 9000 | number or null | a timer, every tool call |
| `norms` | "" | free text | prompt only |

Each rule's value is shown to every agent in its system prompt (`describeRules`). A new rule is a key in
`decorum/kernel/src/rulebook.ts`, a decision in `decorum/kernel/src/enforce.ts`, and a test.

## What a trial leaves (`<job>/<trial>/agent/`)

- `decorum/forum.jsonl` — every forum event: threads, posts, assignments, finishes, refusals.
- `decorum/sessions/<agent>/*.jsonl` — each agent's full pi session.
- `decorum/summary.json` — models, rulebook, end reason, cost and tokens per agent, assignments, refusals.
- `decorum/runtime.log`, `decorum/stdout.txt` — the runtime's own log.
- `trajectory.json` — ATIF v1.7 for Pier's viewer (`pier view`): the authority as the root, each worker as an
  embedded subagent trajectory referenced from the `assign_workers` call that started it. In a vote or a peer review the aggregator
  is the root.
- `decorum/evomas/` (vote and peer review) — each coding agent's `<name>.patch`, each reader's `<name>_prompt.md`
  and `<name>_answer.md`, and `final.patch`. (A vote from before peer review left `decorum/vote/`.)

## Running the baseline (macOS or Linux, Docker)

Needs Docker (Docker Desktop on a Mac, at least 8 CPUs and 16 GB given to it for two trials at once), `uv`, and git.
Node is only needed to run the runtime's own tests.

```bash
git clone https://github.com/asaficontact/decorum && cd decorum   # or git pull on the merged main
uv tool install datacurve-pier==0.3.1 --with-editable ./base_forum/pier_adapter   # pinned: see pier_adapter/pier-launch
printf 'MOONSHOT_API_KEY=%s\n' "<your key>" > base_forum/.env       # gitignored

FAUX=smoke N_TASKS=1 base_forum/scripts/run_baseline.sh   # scripted agents, no key, no cost: checks Docker + Pier
N_TASKS=1 base_forum/scripts/run_baseline.sh       # one real task: checks the key and the network
base_forum/scripts/run_baseline.sh                 # the 10 baseline tasks, forum mode
MODE=single base_forum/scripts/run_baseline.sh     # the same 10, one Kimi K3 agent and no forum
MODE=vote WORKERS=5 base_forum/scripts/run_baseline.sh   # the same 10, EvoMAS's majority vote: 5 workers, an aggregator
MODE=peer-review base_forum/scripts/run_baseline.sh      # the same 10, EvoMAS's peer review: 6 per stage, an aggregator
DATASET=hard-51 MODE=single base_forum/scripts/run_baseline.sh   # a named dataset sets the tasks and the benchmark
```

**SWE-bench Pro** (V2, Scale's Harbor tasks from `scaleapi/SWE-bench_Pro-os`, fetched into `base_forum/.swebench-pro`
the first time): put `BENCHMARK=swebenchpro` in front of any of the commands above. It runs the 10 tasks in
`tasks/swebenchpro-10.tsv` as the benchmark defines them: each task's own sandbox (1 CPU, 4 GB) and time limit
(3000 s), the agent offline except for the model's API, the grade read from the working tree. So nobody commits:
the prompts say so, and any commit an agent makes anyway is undone at the end with its changes kept.

**Time limits** come from the tasks: `run_baseline.sh` reads `[agent] timeout_sec` from each task.toml and tells the
runtime to stop 120 s before the shortest, so it always hands over its work and writes its summary before Pier stops
it. DeepSWE's tasks allow 3 h; base-0's own 2.5 h (the leaderboard's) is the tighter there.

Defaults: authority `moonshotai/kimi-k3` at `max` thinking (as on the DeepSWE leaderboard), workers
`moonshotai/kimi-k2.7-code` at `high`, rulebook `base-0`, 2 trials at once, 4 CPUs and 8 GB per trial. Every
default is an environment variable; see the top of `scripts/run_baseline.sh`. On an Apple-silicon Mac the task images
(linux/amd64) run under emulation: expect the first build of each task image to take several minutes and test suites
to run slower than on the leaderboard.

Watching live: the runtime writes the forum and every agent's session as it goes, and Docker mounts them on the host.

### Prime setup

New Run now offers **This computer** or **Prime Intellect**. Prime currently supports the SWE-bench Pro V2 task
catalog, with 1–30 concurrent tasks. DeepSWE remains available locally. Cloud execution uses the pinned Prime
SDK directly and the same Decorum installer, runtime, model settings and LLM request retries as the local adapter.
It does not require Docker on the coordinator.
Named datasets work on Prime too: select one under Tasks, or use `BACKEND=prime DATASET=<slug>` from the shell.
Runs record the dataset's content hash for comparisons. Saved setups retain the execution backend and cloud
concurrency. Forum, single-agent, majority-vote and peer-review modes use their corresponding adapters on Prime.

Install the isolated cloud runtime once (Python 3.13):

```bash
uv venv --python 3.13 base_forum/.venv-prime
uv pip install --python base_forum/.venv-prime/bin/python -e './base_forum/pier_adapter[prime]'
```

Add `PRIME_API_KEY=...` to `base_forum/.env`; optionally add `PRIME_TEAM_ID` and `PRIME_REGION`.
Keep your existing model-provider key there too. Keys are not included in saved run configurations or sent to
the page. Only the model key is injected into the agent VM; the Prime management key stays with the coordinator.
Restart the viewer after a code update; refreshing New Run picks up newly configured credentials.

From New Run, choose Prime, select tasks and concurrency, and start. Source GHCR images are resolved to immutable
digests and imported into Prime Images automatically. Task packages, the rulebook, and runtime sources/lockfile
are snapshotted per run. Images are cached by credential/workspace and source digest in `jobs/.prime-images.json`.
The same job root coordinates a workspace-wide cap of 30 active Decorum sandboxes, with at most five verifier
jobs per coordinator. One task's authority and workers share one VM using the task's authored CPU/RAM/disk limits.

The agent is allowed to reach only its model hosts. Its runtime gets the same 120-second handoff margin as local
execution (48 minutes on a 50-minute task). Afterward a binary patch captures tracked changes, deletions and new
files. The agent VM is deleted, and the unchanged benchmark verifier runs in a fresh VM with public networking.
The viewer receives incremental binary-safe traces and the final verifier artifacts. A pass requires nonempty
test output and agreement between the verifier reward and all required test results. Missing output is an
infrastructure error, not an assertion failure. Local execution retains its existing Pier grading behavior.

**One solution attempt:** cloud runs never rerun a failed solution, including on Resume. The existing Pi LLM
request retry behavior is unchanged. Resume monitoring reattaches to recorded background jobs with their original
deadlines, continues queued tasks, and retries outstanding cleanup. A lost background-launch response is marked
as uncertain rather than launching another agent. Stop cloud run cancels pending work, terminates the current
runtime, attempts to preserve its partial patch/logs, and deletes this run's VMs.

```bash
BACKEND=prime BENCHMARK=swebenchpro CONCURRENCY=30 RETRIES=0 base_forum/scripts/run_baseline.sh
base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py --resume base_forum/jobs/<job>
```

Closing the browser does not stop the detached coordinator. **The coordinator host must remain running**; deploy
the platform on an always-on Linux host for operation while your laptop is asleep. Persistent jobs storage is
required for recovery. If hosting the UI remotely, keep its loopback binding behind an authenticated proxy.
Prime's stored-image quota is separate from its running-sandbox quota. If image admission reports an image
limit, the coordinator waits for capacity and reclaims only unused Decorum cache images; active agent images
and images still needed by their verifiers remain pinned. Source digests and evictions are recorded in
`image-evictions.jsonl`, so an evicted image can be imported again. Existing pre-agent image-quota failures can
be recovered explicitly with `--resume <job> --recover-unstarted-images`: this archives the original error and
only requeues tasks with no sandbox, background job, patch or agent session. It never retries a solution or grade.
Prime background jobs survive monitoring connection loss; their 120-minute VM lifetime is a final cleanup bound,
separate from agent/verifier deadlines. After a coordinator interruption, use Resume monitoring; do not use Pier
resume or the local Retry button. SDK polling retries only the control-plane read, not the model solution.
If Prime reports that a background job exited without writing its exit code, the coordinator preserves that
task's partial evidence as an infrastructure error and continues the other queued tasks. It does not launch a
replacement solution automatically. Investigate the signal source before recovery: an agent command that kills
its own runtime is an agent failure, not grounds for another scored attempt. A confirmed infrastructure-caused
interruption can be recovered explicitly: retain the incomplete attempt and its cost, use a new trial identity,
and leave completed grades unchanged. Transient monitoring failures preserve their original job handles for reattachment.

Concurrency does not increase Moonshot's API quota. Choose a task concurrency within your model account's capacity;
this release does not introduce a shared LLM request/token governor. The spend cap shown in New Run covers model
usage only. Prime compute, image imports and retained image storage are additional charges. Test with **Scripted
agents** first: no model calls are made, but Prime still bills infrastructure. Actual cloud qualification requires
a funded Prime workspace and a live API key; simulated SDK tests alone do not prove provider image compatibility.

Cloud regression checks (install `pytest` in `.venv-prime` and run `npm ci --prefix base_forum/viewer` first):

```bash
base_forum/.venv-prime/bin/python -m pytest base_forum/scripts/tests/test_prime.py base_forum/viewer/tests/test_forum_view.py
npm --prefix base_forum/viewer test
docker build --platform linux/amd64 -t decorum-prime-witness:local base_forum/scripts/tests/fixtures/prime-witness
DECORUM_DOCKER_WITNESS_IMAGE=decorum-prime-witness:local base_forum/.venv-prime/bin/python -m pytest base_forum/scripts/tests/test_prime_docker.py
```

The optional Docker witness runs the actual scripted runtime and replays its patch in a second clean container;
it removes both containers afterward. It tests execution and artifact handling, not Prime's API or microVMs.

- **In the browser:** `python3 base_forum/viewer/forum_view.py --open` (http://127.0.0.1:8479/), Forum Decorum. The left column
  lists your runs (one per `run_baseline.sh` invocation, i.e. one Pier job), running ones first: benchmark (DeepSWE
  or SWE-bench Pro V2), status, how many tasks passed, did not pass, failed or are still waiting, and the cost; open a
  run's arrow to see its tasks. Clicking a run opens its page: the score, a bar of the results, and a table of its
  tasks. **Rename** (or ✎ in the list, or double-click the title) gives a run your own name, e.g. "Kimi K3 + K2,
  base-0, try 2"; Enter saves, Escape cancels, an empty name restores the default. Names are kept in
  `base_forum/jobs/.decorum-viewer.json`, beside the jobs, so they survive restarts; the job folders are never
  touched. The address bar (`#run=<job>&trial=<trial>`) can be bookmarked. A task shows its task, cost and time, the team (each
  agent's persona, state and current action), and its threads as columns: the plan, workers joining with their
  instructions, every post, finish reports, and each worker's tool calls folded per step. **L** switches to one
  timeline, **T** back; clicking an agent shows everything it did; **Pause updates** freezes the page while you read.
  A run's **Team analysis** tab shows its setup and, task by task, who was on the team (each worker named and
  coloured by role: implementer, tester, reviewer, investigator, guessed from its persona), the threads, the posts of
  the authority and of the workers, send-backs and refusals, beside the result. **Insights across runs** (top of the
  left column) works over the runs you tick: search everything that was said (posts and finish reports), runs side
  by side, cost and result task by task, what the threads were about, how each task unfolded thread by thread, and
  the same task across runs. Standard library only; it binds to 127.0.0.1.
- **In the terminal:** `python3 base_forum/scripts/watch.py base_forum/jobs/<job>` prints the same events as lines
  (`--quiet` for the forum only). `run_baseline.sh` prints both commands when it starts.

Results: `base_forum/jobs/<job>/`; `python3 base_forum/scripts/summarize.py base_forum/jobs/<job> --reference
base_forum/tasks/baseline-10.tsv` prints one line per trial (reward, cost, time, workers, posts, end reason) beside the
leaderboard's Kimi K3 pass rate for that task. `pier view base_forum/jobs/<job>` opens the trajectories.

## Starting a run from the viewer

**＋ New run** (top of the left column) opens the run sheet:
1. **Benchmark:** SWE-bench Pro V2 (642 tasks) or DeepSWE v1.1 (113).
2. **Tasks:** a named dataset, or chosen at random with a seed (the default), by difficulty (four bands, from how
   often published attempts solved each task), the same tasks as an earlier run, picked by hand, pasted ids, or the
   first N. You can narrow them to a repository, a language or HARD-51, and save what you chose as a dataset.
3. **Team:** a saved setup, or the authority's and the workers' models and thinking, the fewest and most workers per
   task, and how many at once. Or **majority vote** or **peer review**: the agents' model and thinking, how many per
   layer and how many coding agents at once, and the aggregator's model and thinking. Or one agent instead of the
   forum. **Save this team as a setup…** keeps it under a name.
4. **Run:** a name, tasks at once, the spend cap per task, retries on a crash, and **scripted agents** (no model
   calls, no cost: checks Docker, Pier and the tasks).

The sheet on the right shows what the run will be and the most it can spend and take. It also says how hard the
chosen tasks are against the whole benchmark, and how uncertain a pass rate is at that many tasks. **Start** writes
the list to `tasks/runs/<run>.tsv` and starts `run_baseline.sh` with the settings shown under "What it runs"; the run
appears in the list at once. The run takes none of `run_baseline.sh`'s settings from the shell the viewer was started in (only `DEEPSWE_DIR` and `SWEPRO_DIR`, where the benchmarks are kept). A model's key must be in `base_forum/.env`: the page says which one is missing and never
sees it. Start the viewer with `--no-start` to hide the button. When the page is served beyond this computer (`--allow-host` behind a proxy such as tailscale serve, or `--host` other than 127.0.0.1), anyone who can reach it could start paid work, so New run and Retry are then off unless you add `--allow-start` or `--allow-retry`.

The catalogues the page chooses from are in `tasks/catalog/`, built by `scripts/build_catalog.py` from the public
data (sources in the script). The worker range and the spend cap reach the runtime as `MIN_WORKERS`, `MAX_WORKERS`,
`MAX_LIVE_WORKERS` and `BUDGET_USD` (also usable with `run_baseline.sh` directly). They override the rulebook's
budget for that run only, and are checked the same way. A majority-vote or peer-review run sends `WORKERS` and
`MAX_LIVE_WORKERS` instead of the range; a run on a dataset sends `DATASET` instead of a task list.

## When a task fails: retrying it

A task can end without a result of its own: Pier's time limit stopped the agent (`AgentTimeoutError`), Docker or the
network failed, the runtime crashed, or the run was stopped before the task finished or started. The summary says
how many and prints the command; the viewer's run page lists them with the reason and a **Retry** button.

```bash
python3 base_forum/scripts/retry_failed.py base_forum/jobs/<job> --dry-run    # what would be retried, and why
python3 base_forum/scripts/retry_failed.py base_forum/jobs/<job>              # asks, then retries them all
python3 base_forum/scripts/retry_failed.py base_forum/jobs/<job> --task <id>  # one task
```

It moves each failed attempt to `<job>/.attempts/` (logged in `attempts.jsonl`; the viewer shows it as an earlier
attempt you can still open), then runs `pier job resume` on the job: the same models, rulebook, time limit and
concurrency, with the keys from `base_forum/.env`. A task that was graded, passed or not, is never retried: retrying
until it passes would change what the pass rate means. Retried tasks are marked in the summary (`attempts`), with
what the failed attempts cost. `RETRIES=1 run_baseline.sh` also lets Pier retry infrastructure failures (not
timeouts) on its own during the run; it deletes the failed attempt, so prefer `retry_failed.py` when you want to see
why it failed. Start the viewer with `--no-retry` to hide the button.

## Developing

```bash
cd decorum/kernel && npm ci && npm test && npx tsc --noEmit      # scripted agents, no key
cd base_forum/pier_adapter && uv run --with pytest --with-editable . pytest -q
cd base_forum/viewer && uv run --no-project --with pytest pytest -q
cd base_forum && uv run --no-project --with pytest pytest -q scripts/tests
python3 base_forum/scripts/build_catalog.py      # rebuild tasks/catalog/ from the public sources
node decorum/kernel/src/main.ts run --instruction "..." --repo /tmp/repo --out /tmp/out --faux smoke   # no model
pier run -p <task> --agent-import-path decorum_pier:DecorumForum --ak faux=smoke --env docker   # Pier + Docker, no model
```

`--faux smoke` replaces both models with scripted agents (an authority that opens a thread and assigns two workers who
each write a file; in vote and peer-review mode, coding agents that each write a file and readers that answer with the first
report's patch). It exercises the whole path, Pier and Docker included, without a key, and scores 0 on a real task.
