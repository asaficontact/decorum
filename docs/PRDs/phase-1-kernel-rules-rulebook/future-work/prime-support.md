# Cut 4: Prime support (deferred, then built)

Owner decision, 1 December 2026: test with local runs first; Prime support is needed once one evolution run
works properly end to end locally. So the Prime work was deferred, not dropped. It was then built on the branch
`phase1/prime` for the benchmark pass and for Evolver runs on Prime with `openai/gpt-6-luna`.

## Status
| Item | Part | Status |
|---|---|---|
| W3.4 | Prime runner: version snapshot layout (`<job>/.runtime/{kernel,prompts,version}`, staged by the adapter's `stage_tree`), the two hashes (`kernel_sha256`, `version_sha256`, from the adapter's `host_hashes`) beside `runtime_sha256`, verification before each trial (B-4); the setup check is the adapter's `main.ts rulebook check --version-dir`; the legacy `rulebook` kwarg and `loadRulebook` are gone from the runner | Done |
| W3.9 | `run_prime.py`: `TASK_IDS` (commas or spaces), `DATASET` as a name or a dataset file path, existing-job refusal, the `job:` line, `DRY_RUN=1` with its `plan:` line (no job folder, no Prime call, keys reported by name only), `RULE_MODE` refusal, `agent/decorum/kernel_exit.json` (the kernel wrapper, with the agent pid file kept) and the job `config.json` `decorum` member (backend `prime`) | Done |
| W3.7 | `run_prime.py --resume` refusing pre-phase-1 jobs (B-7) | Done |
| W4.24 | Rule-mode pass-through in the Prime runner (agent kwarg `rule_mode`, one kernel `--rule-mode` per entry, recorded in `decorum`) | Done |
| Models | `adapter.pi_models_json()` uploaded to `/tmp/decorum-work/pi-models.json` (folder mode 1777, file world-readable) before the kernel starts, so `openai/gpt-6-luna` resolves on the kernel's pi 0.85.1; credentials per provider through the adapter's `PROVIDERS` | Done |
| Parity | `agent/final.diff` and `agent/final_diff.json`, written in the sandbox by the adapter's own `_final_diff_command` and downloaded | Done |
| Cost record | Each trial's `prime.json`: per sandbox `create_requested_at`, `created_at`, `ready_at`, `deleted_at`, `seconds` and `resources` (CPU, memory, disk from `task.toml`); the job `result.json`: `wall_clock` (one entry per coordinator run) and `sandbox_usage` | Done |
| Evolver request R-E-2 | `run_prime.py` honours `<job>/STOP` (cli.md 7.5): no start after it (a start after the first `CONCURRENCY` waits 10 s after the last trial end, then checks), running trials finish, the tasks not started move to `<job>/.not-started/`, the `stopped:` line, exit 3 | Done |
| Evolver request R-E-3 | SIGTERM / SIGINT cancels every trial, deletes every sandbox the coordinator started (and any live sandbox with the job's own label, for a create whose reply was lost), records it in each `prime.json` (`deleted_by: abort`) and the job `result.json` `aborts`, writes the trial's `result.json` with `exception_type: CancelledError` (the collector's cut-short trial), exits 2 | Done |
| Review fixes | Queued trial folders wait in `<job>/.queued/` and move into the job when they start (the Evolver's cost cap sees only started trials; cli.md 7.5 holds during the run); a Prime API outage is retried with backoff for 10 minutes, then the trial is recorded as `MonitoringInterrupted`, its sandboxes are deleted (unless `PRIME_KEEP_ON_INTERRUPT=1`) and the run exits 2; deletes retry transient failures and take a 404 as deleted; the abort has one 8 s deadline, with the label listing alongside the deletes and sandbox creates shielded so their ids are always recorded; an abort during failure handling is an abort; the staged tree is hashed again before upload and the copied snapshot is re-hashed against the recorded hashes; failed deletes and strays count in `sandbox_usage`; a failed kernel gets up to 30 s to write its summary; a read-only preflight call refuses a bad `PRIME_API_KEY` before any job folder | Done |
| Live-pass fixes | The verifier excludes a new file of the patch that the clean environment already made (`git apply --check`, then `--exclude`; recorded as `verifier_apply.excluded`); `--regrade <trial>...` grades finished trials again into `<trial>/regrade/` (with `DRY_RUN`); `PRIME_IMAGE_BUILDS` (default 10); one per-user image cache `~/.cache/decorum/prime-images.json` (`PRIME_IMAGE_CACHE`), the old one beside `JOBS_DIR` read in once; a `FAILED` image build is imported once more, each build recorded in `prime.json` `image_builds` | Done |
| Review of the live-pass fixes | The verifier exclude only for identical content (blob id) or runtime artifacts (`appendonlydir/**`, `*.rdb`, `*.aof`, `dump.rdb`), anything else fails the apply; `--regrade` takes the trial's lock before writing and moves a failed regrade's output aside; `PRIME_IMAGE_BUILDS` checked before any job folder and in `DRY_RUN`; images in use pinned per process beside the shared cache (pid, job, heartbeat; expire with the process), never evicted; a rebuild uses a new tag (`v1-r1`) and lookups use the recorded image path | Done |
| Scale and oracle | `PRIME_MAX_CONCURRENCY` (default 30, 1 to 256) bounds `CONCURRENCY`, `PRIME_IMAGE_BUILDS` and the live-sandbox check, recorded in the job; `--oracle` grades each task's `solution/gold_patch.diff` in a fresh verifier sandbox (no agent, no model, agent `oracle`); the image quota is named once on stderr and recorded as `image_quota` | Done |
| Fast create | Batch admission: each coordinator's broker collects create requests for 0.5 s, lists the `decorum` fleet once (`per_page=1`, the total), subtracts every coordinator's unexpired reservations (ledger `prime-capacity.json` beside the image cache, under the per-user capacity lock; 120 s expiry, renewed by the holder, void when its process is gone), grants what is free; granted creates run 32 at once outside the lock. A created sandbox stays reserved until a listing shows it or 60 s after its id was recorded (a lagging listing cannot cause an overshoot), and is not counted twice once visible. Timing (`base_forum/scripts/tests/bench_prime_admission.py`, by hand; SDK latency scaled 10x down: listing 0.2 s + 1 ms per live sandbox, create 0.1 s): 160 creates across two coordinators took 62.0 s with one listing per create under the lock, about 3.4 s with batch admission. The tests are deterministic (fake clock, latency in event-loop turns) and assert on listings, rounds and load, not time. Live, with 160 allowed and two coordinators, the old path admitted about 3 sandboxes a minute once ~100 were live | Done |
| W7.2 | The Prime half of the real smoke | Remains: paid, run after review |

Tests: `base_forum/scripts/tests/test_prime.py` (mocked SDK), including a launch driven as `evaluate.sh --backend
prime` drives it, read back with the collector's own functions (`collect.trial_folders`, `finished_trials`,
`score_run`, the `decorum` member checked against `loop.hashes`).

## What remains
- The paid Prime smoke (W7.2), then the 20-task pass.
- Evolver side (not edited here; the Evolver team owns `decorum/evolver/collect.py`): its cost cap still ends a Prime
  job by SIGTERM once the trials running at the cap have finished (`Evaluation.watch` creates the stop file only for
  `backend == "local"`). That now works for Prime: queued trials have no folder, so the cap's wait ends with the
  trials running at the cap, and the SIGTERM deletes every sandbox. Now that `run_prime.py` honours `STOP`, the cap
  could use `CostStop` for Prime too, which would let those trials finish their verifier instead.
- The adapter still accepts the legacy kwarg `rulebook` and has `_resolve_rulebook` (only the old Prime runner used
  them); they can be deleted with the adapter tests that cover them.
- `cli.md` 7.4 says `run_prime.py` exits 0 or 2; it now also exits 3 after the stop file, as 7.5 asks. The contract
  text is hash-locked and is not edited here.

## Contract note
`contracts/cli.md` section 7 (launcher table) lists `run_prime.py` behaviour "from `phase1-m3`", and
`evaluate.sh --backend prime` launches through it. The contract text is unchanged.
