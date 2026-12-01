# Q-M5-7: manual viewer checklist (06-test-plan.md section 8)

Run on 2026-12-01 at commit `75a894f` (branch `phase1/m5-finish`, from tag `phase1-m6a`), by the M5 finishing agent.
Each item was checked programmatically where it could be; the owner's signature at the end is still needed.

## Setup

The viewer (`python3 base_forum/viewer/forum_view.py`, standard library, port 8491) was started over three job roots
at once:

| Root | What it holds |
|---|---|
| a staged copy of `base_forum/viewer/tests/schema2/fixtures/pier-jobs/` (via `schema2_fixtures.stage`) | schema 2, **scripted**: the kernel's faux trials `faux-smoke-`, `faux-deadlock-`, `faux-rules-v000-base-*` (built by `schema2/build_fixtures.py`), and the contract fixture jobs `fixture-2*` (one trial with a rule error) |
| a staged copy of `base_forum/viewer/tests/legacy/fixtures/pier-jobs/` (via `legacy_snapshots.stage`) | schema 1, **legacy**: three real trimmed jobs (forum, majority vote, peer review) and four scripted ones |
| `/Users/tawab/Projects/decorum-phase1-jobs/` (read-only, not in the repository) | schema 2, **real**: `base1-hard20-20261201` (13 paid trials, 4 of them `infra_invalid`), `swebenchpro-forum-ansible-smoke-*`, and the M4 Docker smoke `faux-deepswe-forum-v000-base-*` |

Checks used the HTTP API (`/api/runs`, `/api/trial`, `/api/teams`, `/api/insights`, `/api/search`,
`/api/datasets/compare`, `/api/catalog`, `POST /api/runs/start`) and the real page: `index.html` with `trace2.js`,
`app.js` and `analysis.js` run in linkedom, its `fetch` pointed at the live server, then the rendered DOM read
(run list, trial facts, banner, plan table, thread heads, decision and request rows, team cards, agent drawer, Team
analysis and Insights). No browser screenshot was taken.

## Items

| # | Item | How it was checked | Result |
|---|---|---|---|
| 1 | The run list shows the version name for schema 2 runs and the rulebook name for legacy runs | Rendered run list (`#trials .run-card .run-meta`) for all 16 runs | **Pass** after a fix: every schema 2 run shows `v000-base` or `v900-fixture`; legacy forum and single runs now show `base-0` (before, the list showed no rulebook: `app.js` now falls back to it). Vote and peer-review runs show neither, as their run page does (they have no rulebook) |
| 2 | A schema 2 trial shows the plan: every task with state, owner, collaborators, dependencies and thread | Rendered `#plan` for the scripted `faux-rules` trial, the real `base1-hard20` NodeBB-087e6020 and ansible-smoke trials, and the contract trial | **Pass**: columns Task, State, Owner, With, After, Thread; e.g. `K3 Smoke file K3 · closed · m3 · – · K1 · T4 work`; real trial `K3 Tests: ... · in progress · m3 · – · K1, K2 · T2 work`; a cancelled proposed task shows `cancelled` with no owner |
| 3 | Each thread shows its type; the general thread is present | Rendered `#threads .thread-head .tid` | **Pass**: `T1 general`, `T2 work`, ... in every schema 2 trial opened (an `infra_invalid` real trial with no plan shows only `T1 general`) |
| 4 | A refusal row names the rule, the value and the agent; a deferral shows the request and its outcome | Rendered `#threads .decision` and `.request` rows | **Pass**: `task.start = deps_done … Refused kernel’s task.start on K3: …still open: K1.` (scripted); `role.tools = enforce … Refused m4’s write on K4: Your role card (reviewer) says tools: no_edit…` (real); `task.close = manager … Deferred m1’s close_task on K1 (request R1): Close K1?` with `Request R1 approved`; decisions-by-rule panel `task.start = deps_done: 1 refused`, `task.close = manager: 3 deferred` |
| 5 | Each member shows its role card, state and the tasks it worked on; clicking a member shows its session | Rendered `#team .agent` cards; clicked the first member card, read `#drawer` | **Pass**: e.g. `m3 stopped tester · tasks K3 84 model calls` (real); the drawer opens with `Member, implementer, K1 · moonshotai/kimi-k2.7-code · idle · 53 model calls` and its 54 tool calls |
| 6 | A trial with a rule error shows the invalid banner | Rendered `#t-invalid` for the contract trial `RuleEr1` and for a real `infra_invalid` trial | **Pass**: `Invalid trial. It does not count, whatever its reward: a rule failed during the trial … task.verify on task.close: threw.`; real: `… the infrastructure failed (model_api).`; no banner on valid trials |
| 7 | Team analysis and Insights work across a mix of legacy and schema 2 runs without an error | `/api/teams` for all 16 runs, `/api/insights` (all runs and all ticked), `/api/search`, `/api/datasets/compare` on the hard-20 dataset (the real schema 2 job beside the three legacy jobs); rendered Team analysis for schema 2 and legacy runs and the Insights page | **Pass** after a fix: no error anywhere; compare lists the schema 2 job with `invalid: 4` beside the legacy jobs. The Team analysis and Insights text said "authority" and "workers" for schema 2 runs; it now says manager and members (a mix names both). Automated also by `test_team_analysis_insights_and_search_work_across_legacy_and_schema2_runs` |
| 8 | Each legacy trial looks as it did before (compare with a screenshot taken at tag `pre-phase1`) | Instead of a screenshot: the frontend files at tag `pre-phase1` (`git archive pre-phase1 base_forum/viewer/static`) and the current ones each rendered five legacy trials (forum ×2, vote, peer review, single) from the same live backend; head, facts, banner, plan, threads, decisions, panel, team cards, drawer and the whole board text compared. The backend's legacy output is pinned by Q-M0-6 (`test_legacy_viewer_snapshots.py`) | **Pass**: all five trials text-identical; legacy Team analysis text identical. The only differences are the run list's added rulebook name (item 1) and, in `style.css` and `index.html`, additions only (34 lines, no legacy rule changed). Pixel comparison not done: see the owner's check below |
| 9 | New run: the version selector lists the folders under `decorum/versions/`; a scripted run starts and appears | `/api/catalog` `versions`; then `POST /api/runs/start` with `scripted: true`, DeepSWE task `onedump-dump-encryption-pipeline`, version `v000-base` (Docker, no key, no cost) | **Pass**: the selector lists `v000-base` (the only folder; default `v000-base`); the run appeared at once in the list as `running · v000-base`, then finished: one schema 2 trial, `valid`, `manager_done`, 3 tasks, 3 members, job `config.json` with the locked kernel hash `209b4dcf…`. Fix found on the way: `/api/catalog` crashed when `base_forum/.env` was missing (`run_prime.settings`); fixed and tested |

## Notes for the owner

- To start the scripted run from this worktree, Pier had to be given `PYTHONPATH=<worktree>/base_forum/pier_adapter`:
  the installed `datacurve-pier` tool's editable `decorum_pier` points at `/Users/tawab/Projects/decorum` (the main
  checkout, still on `main`). Reinstall it from a phase 1 checkout
  (`uv tool install datacurve-pier==0.3.1 --with-editable ./base_forum/pier_adapter`) before real runs from the page.
- The real `base1-hard20` job holds 4 `infra_invalid` trials (`model_api`) in which the manager called `end_turn`
  about 3,000 times, each refused by `team.min`, until the wall clock: the viewer shows them correctly (banner,
  `team.min = 3: 3429 refused`), but the run itself may deserve a look.
- Left for a person: a visual look at one schema 2 trial and one legacy trial in a browser
  (`python3 base_forum/viewer/forum_view.py --jobs base_forum/viewer/tests/schema2/fixtures/pier-jobs --open`).

## Signature

Checked by: ______________________ Date: ____________ Commit: ____________
