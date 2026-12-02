# base_forum — Decorum's base forum, its launchers and its viewer

The baseline Decorum compares evolved rulebooks against: a **manager** that leads a team of **members** through a
**forum**. The manager reads the task, writes a **plan** of tasks (each with an owner, collaborators, dependencies
and a thread), starts the team, answers the members' requests, verifies the work and ends the trial. Members own
tasks: they work in the repository, post in their threads and close their tasks with a summary and evidence.
Threads are typed: the `general` thread, opened at the start with everyone in it, and `work` threads for tasks.

What the team may do is set by a **version folder** (`decorum/versions/<name>/`): its rules (one TypeScript file per
rule), its `rulebook.yaml` (each rule's value), its role cards and its playbook. The kernel (`decorum/kernel`) runs a
trial against one version and enforces its rules at every action, through a hook bus. The root version is
`v000-base` (rulebook `base-1`); the Evolver (phase 2) makes new versions from it. The kernel is locked
(`decorum/evolver/kernel.lock`): a version changes rules, never the kernel.

The same kernel runs the conditions the forum is compared with: one agent alone, and two of EvoMAS's systems,
majority vote and peer review (see [EvoMAS's systems](#evomass-systems-majority-vote-and-peer-review)). Runs are
compared on **named datasets** (see [Named datasets and setups](#named-datasets-and-setups)). It runs on DeepSWE and
on SWE-bench Pro V2.

```text
decorum/
  kernel/                    the runtime: Node 24 + pi, TypeScript run directly (src/main.ts); locked
  prompts/                   the prompt templates (*.md.j2) of the manager, the members, briefs and refusals; locked
  versions/v000-base/        the root version: manifest.json, rulebook.yaml, rules/, team/, playbook/
  evolver/                   the Evolver interface: check.sh, new_version.sh, kernel.lock, guides/, contracts/
base_forum/
  pier_adapter/              decorum_pier: the Pier agents DecorumForum, DecorumSingle, DecorumVote, DecorumPeerReview
  scripts/run_baseline.sh    the local launcher: N tasks of a benchmark with Pier and Docker
  scripts/watch.py           follow a running job live in the terminal
  scripts/summarize.py       one table per job, against the leaderboard's Kimi K3 reference
  scripts/trace_schema.py    which trace schema a trial wrote, and one view of it for every reader
  scripts/retry_failed.py    run a job's failed tasks again, in the same job, keeping the failed attempts
  scripts/regrade.sh         grade a trial's patch by hand when Pier's verifier step fails
  scripts/datasets.py        named datasets and team setups: list, show, save, resolve
  scripts/test_all.sh        every test suite of both teams
  scripts/clean_tmp.sh       delete the temporary folders old or killed test runs left in $TMPDIR
  tasks/datasets/            the named datasets, one JSON file each, shared through git
  tasks/setups/              the named team setups
  tasks/baseline-10.tsv      DeepSWE: the 10 baseline tasks, with Kimi K3 / K2.7-code reference pass rates
  tasks/swebenchpro-10.tsv   SWE-bench Pro V2: the 10 tasks the collaborators use, with Scale's 2025 per-task results
  viewer/                    Forum Decorum, the viewer: runs, forums, team analysis and insights, live
  rulebooks/base-0.yaml      the rulebook of the jobs from before phase 1, kept for reading them; no launcher uses it
```

## How a forum trial runs

Pier starts the task's sandbox (no network except the model provider's API), uploads the kernel, `decorum/prompts`
and the version folder to `/installed-agent/decorum/`, checks the version (`main.ts rulebook check`), and runs
`node /installed-agent/decorum/kernel/src/main.ts run --version-dir /installed-agent/decorum/version ...` with the
task's instruction. The image installer reuses the image's system tools and installs only what is missing (curl, xz,
git, ripgrep, fd, and a pinned Node under `/opt/decorum`) before the network closes.

Inside, one Node process hosts every agent as a pi session:

1. **The manager** (`-m`, e.g. GPT-6 Luna at `low` thinking, the launchers' default) gets the instruction, pi's coding tools (`read`, `bash`,
   `edit`, `write`, `grep`, `find`, `ls`) and the forum tools. It submits the plan once with `submit_plan` (tasks
   `K1..Kn`, the team with a role card each, and threads), changes it with `amend_plan`, gives a task to a member
   with `assign_task`, sends work back with `reopen_task`, answers a member's request with `decide`, and closes
   threads with `close_thread` (and `merge_member` when the workspace is isolated). Under base-1 it does not edit
   files (`manager.edits: false`), and it cannot end the trial before 3 members have been started (`team.min`): it
   is sent back with the reason.
2. **Members** (`worker_model`, e.g. GPT-6 Luna at `low`, the default) are started by the kernel when their first task starts
   (`team.spawn: on_assign`), each with its role card (`team/implementer.md`, `tester.md`, `reviewer.md`,
   `investigator.md`) and a brief of its task. Besides pi's coding tools they have `claim_task`, `close_task` and
   `propose_task`. Both roles have `post`, `read_thread`, `list_threads`, `list_tasks`, `open_thread`, `join_thread`
   and `wait`.
3. **Messages** reach an agent as forum lines between its tool calls, or return its `wait`. Who is told what follows
   the rules (`thread.notify` per thread type). When every live member waits, the kernel wakes the manager
   (quiescence). The manager is woken at most 60 times after it ends its turn.
4. **The rules** decide each action through the hook bus: allow, refuse (the agent gets the reason), defer (a
   request to the manager, answered with `decide`), notify, or route a message. Every refusal and deferral is logged
   in the forum as a `decision` event naming the rule and its value. A rule that throws, loops or returns an effect
   its hook does not accept is a rule error: the trial goes on and is marked invalid (`rule_invalid`).
5. **The end**: when the manager ends the trial (`trial.end: manager`), or a limit stops it (dollars, wall clock), the
   kernel commits anything left uncommitted (DeepSWE grades `git diff base..HEAD`) unless the commit policy is
   `leave`, writes `summary.json`, and Pier grades the patch in a clean container.

## The version folder and the rulebook

A version folder holds exactly five entries: `manifest.json` (name, parent, the kernel hash it was made for, the
changes and scores), `rulebook.yaml`, `rules/` (one `<key>.ts` per rule and its `<key>.test.ts`), `team/` (role
cards) and `playbook/` (the manager's and the members' playbooks, shown in their prompts). The rulebook of
`v000-base` is `base-1`:

| key | base-1 | other values | what it decides |
|---|---|---|---|
| `forum.manager.edits` | `false` | `true` | whether the manager may write and edit files |
| `forum.workspace` | `shared` | `isolated` | one checkout, or a git worktree per member (kernel option) |
| `forum.team.min` | 3 | integer | members started before the manager may end the trial |
| `forum.team.max` | 6 | integer or null | members in the trial |
| `forum.team.max_live` | 4 | integer | members working at once |
| `forum.team.spawn` | `on_assign` | `upfront` | when member sessions are created (kernel option) |
| `forum.plan.amend` | `manager` | `propose`, `any` | who changes the plan; `propose` defers a member's change to the manager |
| `forum.task.assign` | `manager` | `self_claim` | who gives tasks out |
| `forum.task.start` | `any` | `deps_done` | whether a task waits for its dependencies |
| `forum.task.close` | `self` | `evidence`, `manager` | how a task is closed; `manager` defers an owner's close to the manager |
| `forum.task.files` | `none` | `owned` | whether a member may edit only its task's files |
| `forum.thread.create` | `manager` | `request`, `open` | who opens threads |
| `forum.thread.read` | `all` | `participants` | who reads a thread |
| `forum.thread.post` | `all` | `participants` | who posts in a thread |
| `forum.member.idle` | `quiet` | `tell_manager` | whether the manager is told when a member idles |
| `forum.member.idle_turns` | 3 | integer | idle turns before that (kernel option) |
| `forum.request.timeout_sec` | 600 | integer | how long a request waits for `decide` (kernel option) |
| `forum.trial.end` | `manager` | `all_tasks_closed` | when the trial may end |
| `forum.role.tools` | `enforce` | `ignore` | whether a role card's tool limits hold (a reviewer does not edit) |
| `thread_types.<type>.thread.join` | `open` (general), `assigned` (work) | `request` | who joins a thread of that type |
| `thread_types.<type>.thread.notify` | `mentions` (general), `all` (work) | `digest` | who is told of a post |
| `thread_types.<type>.thread.tools` | `inherit` | `no_edit` | whether edits are allowed while working in that thread |
| `thread_types.<type>.thread.max_members` | null | integer | participants per thread |
| `limits.usd_per_trial` | 10 | number | the trial's dollar budget |
| `limits.wall_clock_sec` | 9000 | number | the trial's wall clock |
| `norms` | "" | free text | shown in every prompt, enforced by nothing |

Each rule's value is described to every agent in its system prompt. The single, vote and peer-review modes load no
rule file; they read only the version's limits. The kernel checks a version as a trial loads it, and prints the
rulebook with every missing key filled in:

```sh
node decorum/kernel/src/main.ts rulebook check --version-dir decorum/versions/v000-base
node decorum/kernel/src/main.ts rulebook check --version-dir decorum/versions/v000-base --set forum.task.close=evidence
node decorum/kernel/src/main.ts rulebook complete --version-dir decorum/versions/v000-base
node decorum/kernel/src/main.ts hash version decorum/versions/v000-base
node decorum/kernel/src/main.ts hash kernel
```

`--set <section>.<key>=<value>` overrides one value for a run (it is checked like the file and recorded in
`summary.json` as `rulebook_overrides`). The **rule mode** (`--rule-mode`, the launcher's `RULE_MODE`) is
`all=enforce` (default), `all=describe_only` or `<rule-key>=describe_only`: a rule in `describe_only` is still
described in the prompts but not evaluated.

### Making and checking a version

`new_version.sh` copies a parent version into a new folder with the locked kernel hash; `check.sh` is the gate a
version must pass (manifest, kernel hash, frozen content, outside changes, static checks, type check, rulebook
check, the rules' own tests, the default check, the base equivalence and a scripted smoke trial). Both are
described in `decorum/evolver/README.md`.

```sh
decorum/evolver/new_version.sh v000-base v001-example
decorum/evolver/check.sh decorum/versions/v001-example --out "$(mktemp -d)/check"
```

## What a trial leaves (`<job>/<trial>/agent/`)

A forum trial writes **trace schema 2** (`decorum/kernel/test/trace.schema.json`):

- `decorum/forum.jsonl` — one event per line, starting with `trial_started` (version, kernel, the resolved rulebook):
  the plan (`plan_submitted`, `plan_amended`), threads (`thread_opened`, `thread_joined`, `thread_closed`), posts,
  tasks (`task_assigned`, `member_spawned`, `task_started`, `task_closed`, `task_reopened`, `task_stalled`,
  `task_cancelled`), rule decisions (`decision`, `notification`, `routing`), requests (`request_opened`,
  `request_closed`), `rule_error`, `quiescent`, `limit_stop` and `note`.
- `decorum/summary.json` — `schema_version: 2`; `valid` and `validity` (`valid`, `rule_invalid`, `infra_invalid`
  with `infra_reason`), the rule mode, the version and kernel hashes, the resolved rulebook and its overrides, the
  final plan, the members (role card, state, tasks, usage), per-rule counts by hook, requests, models, end reason
  (`manager_done`, `manager_wake_limit`, `limits.usd_per_trial`, `limits.wall_clock_sec`, `signal`, `error`), cost
  and tokens.
- `decorum/sessions/<agent>/*.jsonl` — each agent's full pi session (`manager`, `m1`, `m2`, ...).
- `decorum/kernel_exit.json` — the kernel's exit code; `decorum/runtime.log` and `decorum/stdout.txt` — its log.
- `decorum/prompts/` (forum mode) — each agent's exact system prompt (pi's preamble and tool list, then the forum
  prompt), `manager.md`, `m1.md`, ..., written only when it hashes to the `system_prompt_sha256` the summary
  records, and `index.json`, `{agent: {sha256, verified, reason?}}`. The Pier adapter and `run_prime.py` write it on
  the host after the trial; `base_forum/scripts/render_prompts.mjs` rebuilds it for older trials, any mix of job and
  trial folders, skipping trials already verified:

  ```text
  node base_forum/scripts/render_prompts.mjs <job-or-trial>... [--version-dir DIR] [--force]
  ```
- `trajectory.json` — ATIF v1.7 for Pier's viewer (`pier view`): the manager as the root, each member an embedded
  subagent trajectory linked from the tool call that started it. In a vote or a peer review the aggregator is the
  root.
- `decorum/evomas/` (vote and peer review) — each coding agent's `<name>.patch`, each reader's `<name>_prompt.md`
  and `<name>_answer.md`, and `final.patch`.

The single, vote and peer-review modes, and forum jobs from before phase 1, write trace schema 1 (an older forum
of threads, assignments and finish reports). Every reader (`trace_schema.py`, the viewer, `watch.py`,
`summarize.py`) reads both. The job's own `config.json` gains a `decorum` member: the version, both hashes, the
mode, the rule mode, the overrides, the dataset and the tasks.

## Running the baseline (macOS or Linux, Docker)

Needs Docker (Docker Desktop on a Mac, at least 8 CPUs and 16 GB given to it for two trials at once), `uv`, git and
Node 24 (the launcher computes the two content hashes with the kernel).

```text
git clone https://github.com/asaficontact/decorum && cd decorum
uv tool install datacurve-pier==0.3.1 --with-editable ./base_forum/pier_adapter   # pinned: see pier_adapter/pier-launch
cd decorum/kernel && npm ci && cd ../..
printf 'OPENAI_API_KEY=%s\n' "<your key>" > base_forum/.env    # gitignored; the default models are openai/gpt-6-luna
                                                                 # (Kimi models need MOONSHOT_API_KEY)
```

A dry run checks every setting, prints the job, the version, the rule mode and the Pier command, and stops (no
Docker, no clone, no key):

```sh
DRY_RUN=1 N_TASKS=1 base_forum/scripts/run_baseline.sh
DRY_RUN=1 VERSION=v000-base RULE_MODE="task.close=describe_only" DATASET=base_forum/tasks/datasets/ansible-smoke.json base_forum/scripts/run_baseline.sh
DRY_RUN=1 MODE=single DATASET=base_forum/tasks/datasets/ansible-smoke.json base_forum/scripts/run_baseline.sh
```

Real runs:

```sh
# needs a key: Docker and Pier, and but for FAUX=smoke a model key in base_forum/.env and money
FAUX=smoke N_TASKS=1 base_forum/scripts/run_baseline.sh   # scripted agents, no key, no cost: checks Docker + Pier
N_TASKS=1 base_forum/scripts/run_baseline.sh              # one real task: checks the key and the network
base_forum/scripts/run_baseline.sh                        # the 10 baseline tasks, forum mode, version v000-base
VERSION=v001-example base_forum/scripts/run_baseline.sh   # another version (a name, or a folder's path)
RULE_MODE=all=describe_only base_forum/scripts/run_baseline.sh   # every rule described, none enforced
MODE=single base_forum/scripts/run_baseline.sh            # the same 10, one GPT-6 Luna agent and no forum
MODE=vote WORKERS=5 base_forum/scripts/run_baseline.sh    # EvoMAS's majority vote: 5 workers, an aggregator
MODE=peer-review base_forum/scripts/run_baseline.sh       # EvoMAS's peer review: 6 per stage, an aggregator
DATASET=hard-51 MODE=single base_forum/scripts/run_baseline.sh   # a named dataset sets the tasks and the benchmark
```

Every setting is an environment variable, listed with its default at the top of `scripts/run_baseline.sh`:
`BENCHMARK`, `MODE`, `VERSION` (default `v000-base`; the old rulebook variable is refused with a message naming
`VERSION`), `RULE_MODE`, `DATASET` and `TASK_IDS`, `TASKS` and `N_TASKS`, the models and thinking levels
(`AUTHORITY_MODEL` and `AUTHORITY_THINKING` are the manager's, `WORKER_MODEL` and `WORKER_THINKING` the members'),
`MIN_WORKERS`, `MAX_WORKERS`, `MAX_LIVE_WORKERS` and `BUDGET_USD` (recorded as the overrides `forum.team.min`,
`forum.team.max`, `forum.team.max_live` and `limits.usd_per_trial`), `CONCURRENCY`, `RETRIES`, `CPUS`,
`MEMORY_MB`, `JOBS_DIR`, `JOB_NAME`. The job goes to exactly `$JOBS_DIR/$JOB_NAME` (default `base_forum/jobs/...`),
printed as the line `job: <path>`.

**Stopping a run.** While a file named `STOP` exists in the job folder, no further trial starts; trials already
running finish. The launcher then prints `stopped: <n> task(s) not started: <ids>` and exits 3.

```text
touch base_forum/jobs/<job>/STOP
```

**SWE-bench Pro** (V2, Scale's Harbor tasks from `scaleapi/SWE-bench_Pro-os`, fetched into `base_forum/.swebench-pro`
the first time): put `BENCHMARK=swebenchpro` in front of any of the commands above. It runs the 10 tasks in
`tasks/swebenchpro-10.tsv` as the benchmark defines them: each task's own sandbox (1 CPU, 4 GB) and time limit
(3000 s), the agent offline except for the model's API, the grade read from the working tree. So nobody commits
(commit policy `leave`): the prompts say so, and any commit an agent makes anyway is undone at the end with its
changes kept.

**Time limits** come from the tasks: `run_baseline.sh` reads `[agent] timeout_sec` from each task.toml and tells the
kernel to stop 120 s before the shortest, so it always hands over its work and writes its summary before Pier stops
it. DeepSWE's tasks allow 3 h; base-1's own 2.5 h is the tighter there. On an Apple-silicon Mac the task images
(linux/amd64) run under emulation: the first build of each task image takes several minutes.

### One scripted trial, without Docker

The kernel alone, with scripted agents (pi's faux provider): no model, no key, no Docker. It needs a git
repository to work in and an output folder:

```sh
repo="$(mktemp -d)/repo" && mkdir -p "$repo" && git -C "$repo" init -q && echo "scratch" > "$repo/README.md"
git -C "$repo" add -A && git -C "$repo" -c user.name=docs -c user.email=docs@example.invalid commit -qm init
out="$(mktemp -d)/trial"
node decorum/kernel/src/main.ts run --version-dir decorum/versions/v000-base --instruction "Write smoke files." \
  --repo "$repo" --out "$out" --work-dir "$(mktemp -d)" --faux smoke --set forum.task.close=manager
ls "$out" && python3 -c "import json,sys; s=json.load(open(sys.argv[1])); print(s['end_reason'], s['validity'], s['requests'])" "$out/summary.json"
```

`--faux smoke` scripts a manager that plans three tasks for three members (K3 depends on K1), approves any request,
and ends; each member writes a file, runs a passing check, posts and closes its task. Under
`--set forum.task.close=manager` each close is deferred to the manager first. `--faux deadlock` scripts two members
waiting on each other until the kernel's quiescence wake. In vote and peer-review mode the coding agents each write
a file and the readers answer with the first report's patch. Through Pier, the adapter's kwarg `faux=smoke` (the
launcher's `FAUX=smoke`) runs the same scripts in the task's sandbox; they score 0 on a real task.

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
   whole answer. A layer's readers run all at once: in a peer review, reviewers read the creators' patches, revisers
   read those and the reviewers' answers, and the aggregator reads all 3N.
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
query; here they are the same pi agent as the forum's and the single agent's, given the plain instruction, since an
agent that answered with a diff instead of editing the code would leave no patch. EvoMAS captured a patch with
`git diff HEAD`, which loses new files; here they are kept. And because a trial has one budget, a share of the
dollars and the wall clock is kept for the read-only layers (`AGGREGATOR_RESERVE`, 0.15 for a vote, 0.45 for peer
review, split equally between its reviewers, revisers and aggregator): each layer is stopped when its share is
spent, and what each agent has done so far is its report. The aggregator keeps at least 15 minutes of the clock (at
most 40% of it). 150 s before the clock ends the trial, a running aggregator is told to answer now.

**Applying the aggregator's patch, and its one retry.** EvoMAS's aggregator types its whole patch out as text, and
graded it as the SWE-bench harness applies a prediction (`git apply`, `git apply --reject`, `patch --fuzz=5`). Kimi
K2.7 aggregators get the code right but often miscount a hunk's lines in its header, which `git apply` rejects as a
corrupt patch: in two 20-task runs (October 2026) 28 of 32 aggregator patches failed plain `git apply`, and 30 of the
32 apply here, each exactly as written. `patch --fuzz=5` is not used: on one task it applied a patch with lines lost.
The retry with git's error is not in EvoMAS either.

```sh
DRY_RUN=1 DATASET=collaborators-10 MODE=peer-review WORKERS=6 AUTHORITY_MODEL=moonshotai/kimi-k2.7-code \
  AUTHORITY_THINKING=high WORKER_MODEL=moonshotai/kimi-k2.7-code base_forum/scripts/run_baseline.sh
```

## Named datasets and setups

A **dataset** is a named list of one benchmark's tasks, in `tasks/datasets/<name>.json`, committed so everyone runs
the same tasks under the same name: *Collaborator's 10*, *HARD-51*, *Baseline 10* (DeepSWE) and *Ansible smoke* (one
task every setup has solved, for a quick end-to-end check). A dataset never changes once saved; a changed list is a
new name. A run records the dataset it ran as `<name>@<hash>` (the hash is of the benchmark and the task ids), so runs
of the forum, the single agent, the majority vote and peer review on one dataset can be compared task by task.

```sh
python3 base_forum/scripts/datasets.py list
python3 base_forum/scripts/datasets.py show ansible-smoke
```

- **Run on one:** New run → Tasks → **A dataset**, or `DATASET=<name> base_forum/scripts/run_baseline.sh` (it sets
  the tasks and the benchmark); `DATASET=<file> TASK_IDS=<id>,<id>` runs some of a dataset file's tasks.
- **Save one:** choose tasks any way on the run sheet and **Save these tasks as a dataset…**; or on a run's page,
  **Save these tasks as a dataset…**; or `python3 base_forum/scripts/datasets.py save --name ... --from-job <job>`
  (or `--tasks ...`, `--tasks-file ...`).
- **Compare:** Insights → **Compare on a dataset**: one row per task, one column per run on it, passed or not and the
  cost. Runs from before datasets existed that ran exactly a dataset's tasks are included (marked ○).

A **setup** is a named team and its run settings (mode, models, thinking, workers, spend cap, tasks at once,
retries), in `tasks/setups/<name>.json`: New run → Team → **Saved setups** loads one, **Save this team as a setup…**
saves the one shown. Saving a dataset or a setup is off when starting runs is.

## Watching a run and reading its results

- **In the browser:** `python3 base_forum/viewer/forum_view.py --open` (http://127.0.0.1:8479/, over
  `base_forum/jobs`; `--jobs <dir>` for another folder, repeatable). The left column lists the runs (one per
  launcher job), running ones first: benchmark, the version (or, for a job from before phase 1, its rulebook),
  status, how many tasks passed, did not pass, failed or are still waiting, and the cost; an invalid trial is marked
  in its run's task list. **Rename** gives a run your own name, kept in `base_forum/jobs/.decorum-viewer.json`; the
  job folders are never touched. The address bar (`#run=<job>&trial=<trial>`) can be bookmarked.
  A schema 2 trial shows its facts (version, the manager's and the members' models, the rule mode when it is not
  `enforce`), an **invalid trial** banner when it is `rule_invalid` or `infra_invalid`, the **plan** (every task with its state,
  owner, collaborators, dependencies and thread; a task's goal and closing summary as its tooltip), the team (the
  manager, then each member with its role card, state and tasks; clicking an agent shows its session), the
  decisions by rule, the requests and the rule errors, and its threads as columns, each with its type: posts, task
  events, refusal and deferral rows that name the rule key and its value, request rows with their outcome, rule
  errors, and a generic row for an event kind the page does not know. **L** switches to one timeline, **T** back;
  **Pause updates** freezes the page while you read. A run's **Team analysis** tab shows, task by task, who was on
  the team (each member by its role card), the threads, the posts of the manager and of the members, send-backs
  and refusals, beside the result. **Insights across runs** works over the runs you tick, schema 1 and schema 2
  together: search everything that was said (posts, task close reports, rule decisions), runs side by side, cost
  and result task by task. A job from before phase 1 looks as it always did. Standard library only; it binds to
  127.0.0.1.
- **In the terminal:** `watch.py` prints the same events as lines (`--quiet` for the forum only, `--once` to print
  what is there and exit); `summarize.py` prints one line per trial (reward, cost, time, members, threads, posts,
  refusals, tasks closed, validity, end reason) and, with `--reference`, the leaderboard's Kimi K3 pass rate for that
  task. `run_baseline.sh` prints the viewer and `watch.py` commands when it starts. Both read the schema 2 fixture
  jobs the viewer's tests use:

```sh
python3 base_forum/scripts/watch.py base_forum/viewer/tests/schema2/fixtures/pier-jobs/faux-rules-v000-base-20261201T120000Z --once --quiet
python3 base_forum/scripts/summarize.py base_forum/viewer/tests/schema2/fixtures/pier-jobs/faux-rules-v000-base-20261201T120000Z
python3 base_forum/viewer/forum_view.py --help
```

```text
python3 base_forum/viewer/forum_view.py --jobs base_forum/viewer/tests/schema2/fixtures/pier-jobs --open
python3 base_forum/scripts/summarize.py base_forum/jobs/<job> --reference base_forum/tasks/baseline-10.tsv
pier view base_forum/jobs/<job>
```

## Starting a run from the viewer

**＋ New run** (top of the left column) opens the run sheet:
1. **Benchmark:** SWE-bench Pro V2 (642 tasks) or DeepSWE v1.1 (113).
2. **Tasks:** a named dataset, or chosen at random with a seed (the default), by difficulty (four bands, from how
   often published attempts solved each task), the same tasks as an earlier run, picked by hand, pasted ids, or the
   first N. You can narrow them to a repository, a language or HARD-51, and save what you chose as a dataset.
3. **Team:** the version (every folder under `decorum/versions/`; default `v000-base`), a saved setup, or the
   manager's and the members' models and thinking, the fewest and most members per task, and how many at once. Or
   **majority vote** or **peer review**: the agents' model and thinking, how many per layer and how many coding
   agents at once, and the aggregator's model and thinking. Or one agent instead of the forum.
4. **Run:** a name, tasks at once, the spend cap per task, retries on a crash, and **scripted agents** (no model
   calls, no cost: checks Docker, Pier and the tasks).

The sheet shows what the run will be and the most it can spend and take, how hard the chosen tasks are against the
whole benchmark, and how uncertain a pass rate is at that many tasks. **Start** writes the list to
`tasks/runs/<run>.tsv` and starts `run_baseline.sh` with the settings shown under "What it runs" (`VERSION` among
them); the run appears in the list at once. The run takes none of the launcher's settings from the shell the viewer
was started in (only `DEEPSWE_DIR` and `SWEPRO_DIR`, where the benchmarks are kept). A model's key must be in
`base_forum/.env`: the page says which one is missing and never sees it. Start the viewer with `--no-start` to hide
the button. When the page is served beyond this computer (`--allow-host` behind a proxy, or `--host` other than
127.0.0.1), New run and Retry are off unless you add `--allow-start` or `--allow-retry`. The catalogues the page
chooses from are in `tasks/catalog/`, built by `scripts/build_catalog.py` from the public data.

## When a task fails: retrying it

A task can end without a result of its own: Pier's time limit stopped the agent (`AgentTimeoutError`), Docker or the
network failed, the kernel crashed, or the run was stopped before the task finished or started. The summary says how
many and prints the command; the viewer's run page lists them with the reason and a **Retry** button.

```text
python3 base_forum/scripts/retry_failed.py base_forum/jobs/<job> --dry-run    # what would be retried, and why
python3 base_forum/scripts/retry_failed.py base_forum/jobs/<job>              # asks, then retries them all
python3 base_forum/scripts/retry_failed.py base_forum/jobs/<job> --task <id>  # one task
```

It moves each failed attempt to `<job>/.attempts/` (logged in `attempts.jsonl`; the viewer shows it as an earlier
attempt you can still open), then runs `pier job resume` on the job: the same models, version, time limit and
concurrency, with the keys from `base_forum/.env`. A task that was graded, passed or not, is never retried. A job from
before phase 1 is refused, with a message naming the git tag `pre-phase1`. `RETRIES=1 run_baseline.sh` also lets
Pier retry infrastructure failures (not timeouts) during the run; it deletes the failed attempt, so prefer
`retry_failed.py` when you want to see why it failed. Start the viewer with `--no-retry` to hide the button.

## Prime Intellect (cloud)

`scripts/run_prime.py` runs SWE-bench Pro V2 tasks on Prime Intellect sandboxes (up to `PRIME_MAX_CONCURRENCY` tasks at once, default 30, at most 256; no Docker on
the coordinator): per task one agent sandbox, then a fresh verifier sandbox. It takes the settings of
`run_baseline.sh` (`VERSION`, `DATASET`, `TASK_IDS`, `CONCURRENCY`, `RULE_MODE`, `MODE`, `JOBS_DIR`, `JOB_NAME`,
`DRY_RUN`, the models and thinking levels, the worker and budget settings) and runs the same kernel command as the
Pier adapter: the job snapshots `decorum/kernel`, `decorum/prompts` and the version folder into `<job>/.runtime`
(B-4), records `kernel_sha256` and `version_sha256` in the job's `config.json` with its `decorum` member, checks the
version in each sandbox with `main.ts rulebook check --version-dir`, uploads the pi models file for models newer
than the kernel's pi (`openai/gpt-6-luna`), and writes `agent/decorum/kernel_exit.json`, `agent/final.diff` and
`agent/final_diff.json` as a local trial has them. Setup, once (Python 3.13), with `PRIME_API_KEY` (and optionally
`PRIME_TEAM_ID`, `PRIME_REGION`) in `base_forum/.env` beside the model key:

```text
uv venv --python 3.13 base_forum/.venv-prime
uv pip install --python base_forum/.venv-prime/bin/python -e './base_forum/pier_adapter[prime]'
```

### How to launch on Prime

From the repository root (node on `PATH`: the job's hashes come from `main.ts hash`). First a dry run, which checks
everything, builds the snapshot in a temporary folder, prints the `job:` and `plan:` lines and reports the keys by
name only, with no Prime call; then the same command without `DRY_RUN=1`:

```text
VERSION=v000-base AUTHORITY_MODEL=openai/gpt-6-luna WORKER_MODEL=openai/gpt-6-luna \
  DATASET=base_forum/tasks/datasets/swe-pro-hard-mix-20-14vh-4h-2m.json CONCURRENCY=20 DRY_RUN=1 \
  base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py
VERSION=v000-base AUTHORITY_MODEL=openai/gpt-6-luna WORKER_MODEL=openai/gpt-6-luna \
  DATASET=base_forum/tasks/datasets/swe-pro-hard-mix-20-14vh-4h-2m.json CONCURRENCY=20 \
  base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py
base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py --resume base_forum/jobs/<job>
base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py --regrade base_forum/jobs/<job>/<trial> ...
PRIME_MAX_CONCURRENCY=80 CONCURRENCY=80 DATASET=<dataset file> \
  base_forum/.venv-prime/bin/python base_forum/scripts/run_prime.py --oracle
```

`PRIME_MAX_CONCURRENCY` (default 30, 1 to 256) bounds `CONCURRENCY`, `PRIME_IMAGE_BUILDS` and the live sandboxes; a
job records it, so a resume keeps it, and the `plan:` line shows it. It is a limit across jobs: two jobs of 80
launched together need `PRIME_MAX_CONCURRENCY=160` in both. Sandboxes are admitted in batches: each coordinator
collects its create requests for half a second, then, under one lock per user, counts the live sandboxes labelled
`decorum` on the account with one listing call, subtracts every coordinator's reservations for creates still in
flight (the ledger `prime-capacity.json` beside the image cache), and grants what is free. The granted creates run
32 at a time outside the lock. A created sandbox stays reserved until a listing shows it (a listing may lag a create),
or for 60 seconds after its id was recorded, and is never counted twice once visible; a create's reservation expires
after 120 seconds if its coordinator stops renewing it (a crash), or at once when its process is gone. 160 sandboxes
come up in seconds, not in one listing per create (`base_forum/scripts/tests/bench_prime_admission.py` measures it).
The ledger and its lock are per host (beside the image cache in `~/.cache/decorum`): coordinators that share one
`PRIME_MAX_CONCURRENCY` must run on the same host, or the limit can overshoot by the other host's creates in flight. When Prime throttles imports (HTTP 429, too many builds),
the import backs off and retries, and the job's `result.json` counts the events as `image_throttles`. `--oracle` checks the tasks
themselves before a paid screen: a normal job over `DATASET` / `TASK_IDS` whose trials run no agent and call no model.
Each grades its task's reference patch (`solution/gold_patch.diff`, saved as the trial's `model.patch`) in a fresh
verifier sandbox, graded as an agent's trial is; like the task's own `solve.sh`, a reference patch that `git apply`
refuses is applied with `patch --fuzz=5 -p1` (the method is recorded as `verifier_apply.method`); `config.json` names the agent `oracle`
and `result.json` has `"oracle": true`. Only `PRIME_API_KEY` is needed; `DRY_RUN=1` prints the plan without a Prime
call. A task whose reference patch does not score 1 points at the pipeline or the task's environment, not at an agent.
Image imports, the shared cache, the stop file and the abort cleanup work as in any job, so an oracle job also fills
the image cache. When Prime refuses an import with "Image limit exceeded", the runner names the account's image quota
once on standard error and records it in the job's `result.json` as `image_quota`: with fewer image slots than the
different task images you want live, trials wait for a slot.

`--regrade` grades finished trials again from their saved `model.patch`, in a fresh verifier sandbox with no keys,
without a new solution attempt; it writes `<trial>/regrade/` (`reward.json`, which readers take over the original,
the verifier logs, `regrade.json`) and never changes the trial's `result.json` or `verifier/`. With `DRY_RUN=1` it
lists what it would grade; a regrade/ left by a failed regrade is moved to `<trial>/.regrade-old/` first. The verifier
applies the patch with `git apply --binary`. A new file of the patch that the clean environment already has is
excluded only when nothing of the agent's is lost: its content is identical (same blob id), or it is a runtime
artifact (`appendonlydir/**`, `*.rdb`, `*.aof`, `dump.rdb`); any other such file fails the apply. The excluded paths
are in `prime.json` and `result.json` as `verifier_apply` (`excluded`, `identical`, `allowlisted`). Images are
imported up to `PRIME_IMAGE_BUILDS` (default 10) at once, a build that ends `FAILED` is imported once more under a new
tag, and the image cache is one file per user, `~/.cache/decorum/prime-images.json` (`PRIME_IMAGE_CACHE`), shared by
every `JOBS_DIR`, with the images in use pinned beside it so no job evicts an image another still needs; an older
`.prime-images.json` beside `JOBS_DIR` is read in once.

The task folders are read from `SWEPRO_DIR` (default `base_forum/.swebench-pro`; a git worktree can point it at the
main checkout's clone). `BACKEND=prime base_forum/scripts/run_baseline.sh` starts the same runner. Before it makes
the job folder, a real launch makes one read-only Prime call, so a bad `PRIME_API_KEY` exits 2 with no folder. A task
not started yet has no trial folder: it waits in `<job>/.queued/` and moves into the job when its trial starts. While
the job folder holds a file `STOP`, no further task starts; running trials finish, the tasks not started move to
`<job>/.not-started/`, and the runner exits 3. SIGTERM or SIGINT (Ctrl-C) deletes, within 8 seconds, every sandbox
the coordinator started (also one being created, and one whose create reply was lost, found by the job's own label),
records it in the job's `result.json` `aborts`, and exits 2. If the Prime API stays unreachable for 10 minutes while
a trial is watched, that trial is recorded as failed (`MonitoringInterrupted`), its sandboxes are deleted, no further
trial starts and the runner exits 2 (`PRIME_KEEP_ON_INTERRUPT=1` keeps them instead, for `--resume`). Each trial's `prime.json` records each sandbox's create, ready and delete times and its CPU,
memory and disk, and the job's `result.json` its wall-clock runs (`wall_clock`) and sandbox totals
(`sandbox_usage`), for the Prime cost estimate. A cloud run never reruns a failed solution, including on resume.
The coordinator host must keep running for the run to progress. Prime compute and image storage are billed apart
from the model's spend cap.

## Developing

Every suite of both teams, with per-suite counts; it fails on any failure or skip:

```sh
# not run: the whole test run (this README's own test is in it)
base_forum/scripts/test_all.sh
base_forum/scripts/test_all.sh viewer-py viewer-node scripts
```

`test_all.sh` runs each suite with `TMPDIR` set to a fresh folder under one per-run root in `$TMPDIR` (pytest's
`--basetemp` inside it) and deletes that root on exit, after a `chmod -R u+rwX`, since tests build read-only trees.
What a killed run, or a test run by hand, leaves in `$TMPDIR` (`decorum-*` folders, pytest's `pytest-of-$USER/`)
`clean_tmp.sh` deletes: `decorum-*` and `pytest-*` folders older than `--hours` (default 6, by the newest file inside,
so a live run's folders are kept) and pytest's abandoned `garbage-*` folders at any age. It prints what it frees;
`--dry-run` lists what it would delete and deletes nothing:

```sh
base_forum/scripts/clean_tmp.sh --dry-run
base_forum/scripts/clean_tmp.sh --hours 24
```

```text
cd decorum/kernel && npm ci && npm test && npx tsc --noEmit        # the kernel, scripted agents, no key
python3 base_forum/scripts/build_catalog.py                        # rebuild tasks/catalog/ from the public sources
python3 base_forum/viewer/tests/schema2/build_fixtures.py scripted # rebuild the viewer's schema 2 kernel fixtures
```

The kernel, `decorum/prompts` and the contracts are hash-locked (`decorum/evolver/kernel.lock`): changing them needs
a reviewed relock (`decorum/evolver/lock_kernel.sh`). The readers (`base_forum/scripts`, `base_forum/viewer`) and
this file are not locked.
