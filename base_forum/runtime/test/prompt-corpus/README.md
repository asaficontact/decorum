# Prompt corpus (phase 1 W0.7, test Q-M0-4)

Every text `src/prompts.ts` produces, over the matrix of test Q-M0-4, as it is at M0. Milestone M2 ports the
prompts to Nunjucks templates and **must reproduce this corpus byte for byte** (Q-M2-1; the only allowed
difference is the forum marker line of TP-10, which the M2 comparison ignores). Nothing changes these texts
before M2.

## Files

- `corpus.ts`: the matrix (`cases()`: a stable id, the producing function and its exact arguments for each case),
  the producers (`PRODUCERS`: today the real exported functions of `src/`), and the codec of the saved file
  (`encodeCorpus`, `decodeCorpus`, `loadCorpus`).
- `corpus.json`: the saved texts. Generated; do not edit by hand.
- `../prompt-corpus.test.ts`: regenerates every case and asserts byte equality with `corpus.json`, the exact set
  and order of case ids, and the matrix size (so a silently shrunken matrix fails).

## Regenerating

Normal test runs never write the corpus. Re-record only when a prompt change is intended (never in M0 to M2):

    cd base_forum/runtime
    CORPUS_RECORD=1 node --test test/prompt-corpus.test.ts

Then review the diff of `corpus.json`: changed cases show as changed lines under `"text"`, changed or new
wording as lines under `"lines"`.

## Reading a case

`corpus.json` stores each distinct line once, in `"lines"`. Each case id maps to the list of its line numbers,
with runs of consecutive numbers written `a-b`. A case's text is those lines joined with `"\n"`, exactly (12.8 MB
of text in 3216 cases and 2252 distinct texts, saved in about 0.8 MB). To print one:

    node -e 'import("./test/prompt-corpus/corpus.ts").then(m => console.log(m.loadCorpus().get(process.argv[1])))' 'digest:events=several,status=yes'

For M2: render each case of `cases()` with the templates (its `fn` and `args` give the inputs) instead of
`PRODUCERS`, and compare with `loadCorpus().get(id)`.

## The matrix

Case ids are `<function>:<key>=<value>,...`. The 1280 cells of the rulebook matrix are:

| Dimension | Values | Maps to |
|---|---|---|
| `workspace` | shared, isolated | rulebook `workspace` |
| `authority` | manager, player | rulebook `authority` |
| `closing` | self, evidence | rulebook `closing` |
| `visibility` | all, participants | rulebook `visibility` |
| `posting` | all, participants | rulebook `posting` |
| `commit` | commit, leave | the runtime's `commitPolicy` option (`--commit-policy`), passed to the prompt functions |
| `team` | none (0, null), at-least (3, null), at-most (0, 6), between (3, 6), exactly (4, 4) | `budget.min_workers_total`, `budget.max_workers_total` |
| `limits` | set ($10, 9000 s), null (null, null) | `budget.usd_per_trial`, `budget.wall_clock_sec`; `max_live_workers` cannot be null and is 4 |
| `norms` | empty, set (two lines) | rulebook `norms` |

Each rulebook is read by the real `parseRulebook`. Per cell:

- `authority:<cell>`: `authoritySystemPrompt` (repo `/app`, worker model `moonshotai/kimi-k2.7-code`).
- `worker:<cell>,branch=yes`: `workerSystemPrompt` for worker `w1` with branch `decorum/w1` (cwd
  `/work/worktrees/w1` when isolated, `/app` when shared).
- `worker:<cell>,branch=no`: the same without a branch, shared workspace only. The runtime gives a branch exactly
  when the workspace is isolated; an isolated worker without a branch is never produced (its text would read
  "branch undefined") and is not recorded.

Plus 16 single cases: the authority and worker prompts with the commit policy omitted (`RuntimeOptions.commitPolicy` unset),
a worker with an empty persona and goal, `workerFirstPrompt` (multi-line and one-line instructions), `digest`
(one event and ten events of every kind, each with and without the status line), `WORKER_NUDGE`, and the min-team
re-prompt (the authority ending its turn with too small a team; `"[rulebook] "` + `checkFinishTrial`'s reason, as
`runtime.ts` sends it) for the at-least, between and exactly team ranges, with 0 and `min - 1` workers started.
