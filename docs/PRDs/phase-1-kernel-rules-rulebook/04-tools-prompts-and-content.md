# 04 — Tools, prompts and base content

Status: draft for implementation · Phase 1.
Requirement ids here start with `T-` (tools), `TP-` (templates and prompts) and `C-` (base content: playbook,
team library, scripted agents). Hooks, effects and rule keys are defined in `03-rules-and-rulebook.md`.

---

## 1. Tools after milestone M4

Every agent keeps pi's coding tools: `read`, `bash`, `edit`, `write`, `grep`, `find`, `ls`.

### 1.1 Principles

- **T-1** Which tools an agent has never depends on a rule value. Rules refuse calls; they do not add, remove or
  reshape tools. The one exception is the kernel option `workspace: isolated`, which adds `merge_member`.
- **T-2** Every forum tool raises its hook through the hook bus before acting. A refusal is returned as the
  tool's error text, starting with `Refused by the rulebook (<rule key>): `.
- **T-3** A tool error that is not a rule decision (unknown id, closed thread, invalid plan) names the problem
  and what would be valid, and is logged as a `note` (TR-4).
- **T-4** Tool parameter schemas are fixed. `evidence` on `close_task` is always optional in the schema.
- **T-5** `assign_workers` and `finish` are removed in M4. No alias is kept.

### 1.2 Tools both the manager and members have

| Tool | Parameters | Hook(s) raised | Result |
|---|---|---|---|
| `post` | `thread`, `text`, `kind?` (`note`, `question`, `answer`, `objection`, `approval`, `decision`; default `note`) | `thread.post` first; if allowed and the caller is not a participant, `thread.join` (cause `post`), whose refusal does not undo the post; then `message.route` | `Posted P7 in T2.` The kind is a tag rules can read (S-10a); the kernel attaches no meaning to it. |
| `read_thread` | `thread` | `thread.read` | Header (id, title, type, status, owner, participants, tasks, goal) and every post. |
| `list_threads` | none | `thread.read` per thread, to decide what to show (F-30) | One line per thread: id, title, type, status, owner, participants, post count, and how many posts the caller has not been sent. Then the member status line. |
| `list_tasks` | none | none: the plan is visible to every agent | One line per task: id, title, state, owner, collaborators, open dependencies, thread. Then pending requests that involve the caller. |
| `open_thread` | `type`, `title`, `goal`, `tasks[]` (optional) | `thread.create` | `Opened T3 "..." (work).` or the request text when deferred. |
| `join_thread` | `thread` | `thread.join` (cause `self`) | `Joined T3.` |
| `wait` | `timeout_sec` (10 to 1800, default 600) | none | The messages that arrived, or the timeout line with the member status line. For the manager it returns at once when no member has a task in progress and no task can start, as today. When every live member is itself waiting, the kernel's quiescence wake returns the manager's `wait` (N-4). |

### 1.3 Manager only

| Tool | Parameters | Hook(s) raised | Notes |
|---|---|---|---|
| `submit_plan` | `tasks[]`: `{ title, goal, instructions, owner?, collaborators[], depends_on[], files[], labels[] }`; `team[]`: `{ name?, role_card?, persona? }`; `threads[]` (optional): `{ type, title, goal, tasks[] }` | `plan.submit`, then probes of `thread.create` per thread and `task.assign` per owned task (P-4a); on success those hooks are raised for real, then the kernel evaluates `task.start` | Once per trial. Tasks get ids `K1..Kn` in list order; `depends_on` and `threads[].tasks` use those ids. A second call is an error that points to `amend_plan`. Atomic: if anything is refused nothing is created and every refusal is listed. |
| `amend_plan` | `add_tasks[]`, `update_tasks[]` (`{ id, ...fields }`), `cancel_tasks[]` (`{ id, reason }`), `add_members[]` | `plan.amend` once per change | Each change is decided separately; the result lists each outcome. |
| `assign_task` | `task`, `owner`, `collaborators[]?`, `instructions?` | `task.assign` | Sets the task's owner. Allowed on `pending`, `stalled` and `in_progress` tasks; see the transition table (P-6) for what the old owner is told. |
| `reopen_task` | `task`, `reason` | `plan.amend` (kind `reopen_task`) | The task returns to `pending`, keeps its owner, and the owner is told the reason. This is how the manager sends work back. |
| `close_thread` | `thread`, `summary` | `thread.close` | Manager only, whoever opened the thread. Closing a thread does not close its tasks. |
| `decide` | `request`, `decision` (`approve` or `reject`), `note?` | re-raises the deferred hook on approve (F-19) | Manager only in phase 1. |
| `merge_member` | `member` | none | Present only under `workspace: isolated`. Same behaviour as today's `merge_worker`. |

### 1.4 Member only

| Tool | Parameters | Hook(s) raised | Notes |
|---|---|---|---|
| `claim_task` | `task` | `task.assign` with `claim: true` | Valid on a pending task with no owner. |
| `close_task` | `task`, `summary`, `evidence?` | `task.close` | The caller must own the task (BR-8). On success the result tells the member its next task, or that it has none. A second close of a closed task is a no-op reply, as a second `finish` is today. |
| `propose_task` | `title`, `goal`, `depends_on[]`, `files[]` | `plan.amend` (kind `add_task`) | The new task has no owner. |

The manager may also call `close_task` on any task (to close work it verified itself or to clear a stalled task).

### 1.5 What an agent is told when things happen to it

Forum events reach agents through `digest.md.j2` as lines beginning `[forum]`. Schema 2 lines:

| Event | Line |
|---|---|
| post | `[T2] m1: <text>` |
| task assigned | `[K3] assigned to you by manager` |
| brief (task started) | rendered by `brief.md.j2`, delivered as a prompt, not a digest line |
| task closed | `[K3] closed by m1: <summary>` and `Evidence: ...` when given |
| task stalled | `[K3] m2 stopped without closing it: <last text>` |
| task reopened | `[K3] reopened by manager: <reason>` |
| request | `[R1] m2 asks to <action>. Rule: <rule key>. Answer with decide.` |
| request outcome | `[R1] approved by manager` / `rejected: <note>` / `expired` / `approved, then refused: <reason>` |
| notification | `[rule <key>] <text>` |
| thread closed | `[T2] closed by manager: <summary>` |
| mention without read permission | `You were mentioned in T4, which you may not read.` |

---

## 2. Prompts as templates

### 2.1 Engine

- **TP-1** Prompts are Nunjucks templates in `decorum/prompts/`, file extension `.md.j2`. Nunjucks implements
  Jinja2's syntax in JavaScript; it is not Python Jinja2, and templates use only the common subset (variables,
  `if`, `for`, `include`, `set`, the `join`, `trim`, `length` and `default` filters).
- **TP-2** The environment is created once per trial with `autoescape: false`, `throwOnUndefined: true`,
  `trimBlocks: true`, `lstripBlocks: true`. An undefined variable is a crash at start-up, never an empty string.
- **TP-3** Every template begins with a comment block listing its variables and their types. A test renders each
  template with a fixture context and fails if the context has a key the template does not use or the template
  uses a variable the comment does not list.
- **TP-4** The Nunjucks version is pinned exactly in `kernel/package.json`, as every dependency is today.

### 2.2 Templates and their variables

| Template | Rendered for | Variables |
|---|---|---|
| `manager.md.j2` | The manager's system prompt (appended to pi's own) | `repo`, `member_model`, `commit_policy`, `thread_types[]` (name, description), `role_cards[]` (name, when_to_use), `playbook` (text of `playbook/manager.md`), `reference_guide` (rendered text) |
| `member.md.j2` | Each member's system prompt | `name`, `persona`, `role_card` (or null), `cwd`, `branch` (or null), `commit_policy`, `playbook` (text of `playbook/member.md`), `reference_guide` |
| `reference_guide.md.j2` | Included by both | `rulebook_name`, `forum_rules[]` (key, value, sentence), `thread_types[]` (name, description, rules[] with sentences), `limits` (text), `norms`, `tools[]` (name, one line), `limits_of_enforcement[]` (text) |
| `brief.md.j2` | A member's prompt when a task starts | `task` (id, title, goal, instructions, files, labels, depends_on with their summaries), `thread` (id, type, or null), `collaborators[]`, `manager` |
| `digest.md.j2` | Messages delivered to an agent | `lines[]`, `status` (member status line, or null) |
| `nudge.md.j2` | The kernel's re-prompt to a member whose turn ended with its task in progress (H-10); today's `WORKER_NUDGE` | `task`, `consecutive` |
| `refusal.md.j2` | Wraps a refusal | `rule`, `reason` |
| `manager_sent_back.md.j2` | Re-prompt when `trial.end` is refused | `reason` |

- **TP-5** The reference guide is the single place agents learn the rules. It is generated: one sentence per
  active rule and kernel option, from that rule's `describe` text for its current value, grouped as "Forum
  rules" and one block per thread type. It ends with the limits and, when not empty, the norms.
- **TP-6** No fixed template states a policy that a rule could change. After M4, `manager.md.j2` and
  `member.md.j2` say who the agent is, how the forum's objects work, what each tool does, the commit policy, and
  how the trial ends. Sentences such as "only you commit", "you do not edit files", or "start between 3 and 6
  members" come only from `describe` text. Otherwise a frozen prompt would contradict an evolved rulebook.
- **TP-7** The reference guide includes a fixed "Limits of enforcement" paragraph stating that shell commands
  can change files without a rule seeing it in advance (H-17, H-18).

### 2.3 Two steps: port, then rewrite

- **TP-8 (milestone M2)** The first conversion is a mechanical port of today's `prompts.ts`. Templates may
  branch on rule values (`{% if rb.workspace == "isolated" %}`) exactly where the TypeScript does today, and the
  rules block still comes from the kernel's `describeRules` function, unchanged: its fixed order and its single
  merged "Budget" sentence cannot be rebuilt from per-rule sentences byte for byte. The acceptance test is byte-identical output to the old
  functions for the corpus recorded in test Q-M0-4.
- **TP-9 (milestone M4)** The templates are rewritten for plans, tasks, thread types and the manager/member
  names, and TP-5 and TP-6 take effect. The M2 snapshot tests are replaced by new approved snapshots.

### 2.4 How scripted agents and tests identify an agent

Today the test harness and `faux.ts` find out which agent a model call belongs to by matching the system prompt
(`You are "authority"`, `worker "<name>"`). That couples tests to prompt wording.

- **TP-10** In forum mode every agent system prompt ends with a fixed marker line:
  `<!-- decorum-agent: <name> role: <role> -->`. The harness (`test/helpers.ts`) and `faux.ts` identify forum
  agents by the marker. Introduced in M2 without changing the rest of the prompt text (the snapshot comparison
  ignores this one line); from then on forum prompt wording can change without breaking test plumbing. Single,
  vote and peer-review prompts get no marker (K-6 freezes them) and keep today's identification by worktree path
  and first message.

---

## 3. Base playbook (frozen in phase 1)

`versions/v000-base/playbook/` holds strategy text. It is not enforced and the Evolver does not edit it in
phase 1. It is frozen before the noise run: the `hash version` of `v000-base`, which covers `playbook/` and
`team/`, is recorded first, in the Evolver run's `preregistration.md` and in `baseline-results.md` (W6.7,
E-17). `v000-base` is the Evolver's c000, so a later change would void the baseline.

- **C-1** `manager.md` is today's "How you run a task" and "Ground rules" sections of `authoritySystemPrompt`,
  adapted to plans and tasks, with every sentence a rule now owns removed. It covers: reading the instruction and
  writing one requirement per variant; turning requirements into tasks with one owner per requirement and per
  file; what a complete brief contains; choosing a thread type; following the work through `wait` and posts;
  verifying each closed task yourself and reopening it with the exact gap; when to stop.
- **C-2** `member.md` is today's worker "How you work" section, adapted: plan before editing, stay in the task's
  files, tell others what they rely on, verify, close once with a report that lists each requirement and its
  evidence, and what to do when blocked.
- **C-3** `examples/` holds two short worked examples (a single-task plan; a three-task plan with one
  dependency). They are not loaded into prompts in phase 1; they exist so the folder's purpose is clear and so
  phase 2 has a starting point.
- **C-4** A test asserts that the playbook files and the fixed templates contain none of the reserved policy
  phrases, so policy stays in `describe` text. The list lives in `kernel/test/reserved_phrases.txt` and starts
  with: "must not edit", "may not write", "only the manager", "only you commit", "at most", "at least",
  "between", "you may read only", "you may post only".

---

## 4. Base team library (frozen in phase 1)

Frozen, like the playbook, before the noise run (W6.7, E-17).

- **C-5** A role card is a Markdown file `team/<name>.md` with YAML front matter:

  ```markdown
  ---
  name: tester
  when_to_use: The change needs new tests, or existing tests must be run and read carefully.
  tools: inherit            # inherit | no_edit
  thread_types: [work]
  ---
  You write and run tests. You prove each requirement with a failing-then-passing test, never weaken an
  existing test, and report the exact commands you ran with their output.
  ```

  The body is the persona. `tools: no_edit` is enforced by rule `role.tools` (BR-13). `thread_types` is advice
  to the manager and is enforced by nothing in phase 1.
- **C-6** The base ships four cards, matching the roles the viewer already recognises: `implementer`, `tester`,
  `reviewer` (`tools: no_edit`), `investigator` (`tools: no_edit`).
- **C-7** The manager sees each card's name and `when_to_use` in its prompt. In `submit_plan` and `amend_plan` a
  team entry may name a card, name a card and override its persona, or give a persona with no card. The trace
  records the card on `member_spawned`.
- **C-8** A card that fails to parse, or names an unknown thread type or tools value, is a configuration error
  at start-up.

---

## 5. Scripted agents (`--faux smoke`)

- **C-9** Through M3 the scripted forum trial is unchanged (open a thread, `assign_workers` three workers, each
  writes a file, posts and finishes).
- **C-10** From M4 the scripted forum trial is: the manager runs `grep` and `find` (the sandbox tool check kept
  from today), calls `submit_plan` with three tasks, three members (`m1` and `m2` with the `implementer` card, `m3` with the `tester` card; neither card is
  `no_edit`), one owner per task, a dependency (K3 depends on K1) and one `work` thread per task; each
  member writes its file, runs a trivial passing test command, posts in its thread, and calls `close_task` with
  evidence; the manager waits until all three are closed, commits (or
  leaves, per commit policy), closes the threads and ends. The script reads the marker line (TP-10), not prompt
  wording.
- **C-11** A second script, `--faux deadlock`, is used only by tests: two members each wait on the other and the
  manager waits on both. The kernel's quiescence wake must return the manager's `wait`, and the trial must end
  with `manager_done` (requirement N-4).
- **C-11a** Scripted trials for a particular rule (for example "close refused, then allowed") are written in
  that rule's test file with the harness in `kernel/src/testing.ts`; they are data in the version folder, not
  kernel code.
- **C-12** The vote, peer-review and single scripted trials are unchanged.

From M4 the `--faux smoke` forum trial is also what `evaluate.sh --backend faux` runs for each trial (E-15a),
so the Evolver team can exercise its loop for free against real rule files. Phase 1 provides the scripted
trial (W4.18); the switch of the faux backend to it is the Evolver team's work item WE6.2.
