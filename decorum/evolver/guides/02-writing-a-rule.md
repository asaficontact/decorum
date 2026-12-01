# 02: Writing a rule

Draft (phase 1, W6.9). The rule file contract, then the worked example `task.verify` from an empty child to a
passing gate, then the test harness and the common mistakes.

## The rule file contract

A rule is one file `rules/<key>.ts` whose default export is a `RuleFactory` (types in `decorum/kernel/src/api.ts`).
The kernel calls the factory once with the effect constructors and validates what it returns:

| Field | Meaning |
|---|---|
| `key` | The rulebook key; equals the file name without `.ts`. Lowercase dotted words: `task.verify` |
| `scope` | `["forum"]`, `["thread_type"]` or both: where the value may be set (guide 01, "Which value a rule receives") |
| `enforcement` | `"prevented"` (the kernel stops the action), `"detected"` (the rule learns after the fact and can only notify) or `"prompt"` (it only adds text) |
| `value` | `{ kind: "enum", values: [...] }`, `{ kind: "bool" }`, `{ kind: "int", min, max, nullable? }`, or `{ kind: "object", fields: { name: <one of the three> } }`; no nesting |
| `default` | A value of `value`. For a rule that is not in `v000-base` it must be a **no-op**: under it every handler allows and returns nothing else |
| `describe` | One sentence per enum value (or a function of the value for the other kinds), at most 200 characters each. Agents read these sentences in their prompt; the refusal should use the same words |
| `on` | Hook name to handler: `(event, state, value) => effect \| effect[] \| undefined` |

A handler returns `allow()` (or nothing), `refuse(reason)`, `defer(state.manager, question?)`, `notify(agents, text)`
or `route({ deliver, queue })`, or an array of them. Each hook accepts only some effects
([`../reference/hooks.md`](../reference/hooks.md)); any other is discarded and logged as a rule error.

What the loader and the gate enforce:

- **Type imports only.** The one import allowed is `import type { RuleFactory } from "../../../kernel/src/api.ts";`.
  The only export is `export default rule;`, written as the file's last statement.
- **No forbidden identifier.** The handler runs in a sandbox without `process`, `require`, `fetch`, timers
  (`setTimeout`, `setInterval`, `setImmediate`, `clearTimeout`, `clearInterval`, `clearImmediate`, `queueMicrotask`),
  dynamic `import()`, `eval`, `Function`, `Date` or `Math.random`. Using one is a load error and a gate failure (as a
  property name, `x.Date`, or an object key, `{ Date: 1 }`, they are allowed). Read time from `state.clock`.
- **Synchronous code only.** A file containing the keywords `async` or `await` (outside comments, strings and regular
  expressions), or a dynamic `import()`, is a load error; `Promise` does not exist in the sandbox. Return the effect
  directly; a returned promise counts as a thrown error.
- **Exact syntax.** In code (outside strings, template text, regular expressions and comments) no backslash and no
  non-ASCII character (identifiers are ASCII), no `<!--` or `-->`, and no `/` that could be read either as division
  or as a regular expression (put the expression in parentheses). Only TypeScript that Node can strip: no `enum`, no
  `namespace`, no parameter properties.
- **Pure.** No I/O, no model calls, no state kept between calls (module-level `const` data is fine; nothing that
  changes). `event` and `state` are deeply frozen. To know what the rule already did, read `state.effects(key)`.
- **Bounded.** A handler that throws, or runs longer than 1,000 ms, is stopped and logged as a rule error; one rule
  error makes the whole trial invalid and it counts as a fail (guide 04). Refusal reasons and notice texts are cut at
  500 characters.
- **Deferral goes to the manager.** `defer` with any approver other than the manager, or on an action the manager
  itself took, is discarded. Only `plan.amend`, `task.assign`, `task.close`, `thread.create` and `thread.join`
  (cause `self`) can be deferred.
- **One test file.** `rules/<key>.test.ts` beside it, run with `node --test`. It covers every value; for an added rule
  it also asserts that every handler allows under the default.

## The worked example: `task.verify`

A task may not close unless its owner ran a successful test command while working on it. It uses the tool-call
history of the state view (`state.toolCalls(member)`), is easy to see in a trace, and is not in the base.

**Step 1. Make the version.** In the proposer workspace the child already exists; skip this step there.

```sh
decorum/evolver/new_version.sh v000-base v001-example
```

**Step 2. Write the rule** as `decorum/versions/v001-example/rules/task.verify.ts`:

```ts
// file: decorum/versions/v001-example/rules/task.verify.ts
import type { RuleFactory } from "../../../kernel/src/api.ts";

const TEST_COMMAND = /\b(pytest|go test|npm (run )?test|yarn test|cargo test|mvn test|tox|rspec|jest|mocha)\b/;

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "task.verify",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["off", "test_run"] },
  default: "off",
  describe: {
    off: "Verification: nothing is required before closing a task.",
    test_run: "Verification: a task closes only after its owner ran a test command that succeeded while working on it.",
  },
  on: {
    "task.close": (event, state, value) => {
      if (value === "off" || event.actor.role === "manager") return allow();
      const ran = state.toolCalls(event.actor.name).some(
        (c) => c.task === event.task && c.tool === "bash" && !c.is_error && TEST_COMMAND.test(c.command),
      );
      return ran ? allow() : refuse("Run the tests that cover this task and close it once they pass.");
    },
  },
});
export default rule;
```

The default `off` is a no-op; the manager is never refused; the handler branches on `value`, so the rule does
nothing until the rulebook turns it on. The regular expression is a literal (backslashes are allowed inside one).

**Step 3. Write its test** as `decorum/versions/v001-example/rules/task.verify.test.ts`. The first tests call the
handler directly (harness level 1); the last runs a whole scripted trial (level 2) in which the member's first
close is refused by `task.verify` and its second succeeds after a test command. The rule's limits are stated at the
top.

```ts
// file: decorum/versions/v001-example/rules/task.verify.test.ts
// task.verify: both values, the no-op default, the sandbox load and one scripted trial.
// Limits: the rule sees the first 200 characters of a command and the member's last 200 tool calls, and it
// trusts is_error: a command that exits 0 counts as a passing test run.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertNoOpDefault, assertRefuses, call, callHandler, loadRuleFile, makeEvent, makeState, manager, member, runScriptedTrial, say } from "../../../kernel/src/testing.ts";
import rule from "./task.verify.ts";

const close = makeEvent("task.close", { actor: member("m1"), task: "K1", owner: "m1", summary: "Done.", evidence: null });
const passed = makeState({ toolCalls: { m1: [{ tool: "bash", task: "K1", is_error: false, exit_code: 0, command: "pytest -q tests/test_app.py" }] } });
const failed = makeState({ toolCalls: { m1: [{ tool: "bash", task: "K1", is_error: true, exit_code: 1, command: "pytest -q" }] } });
const elsewhere = makeState({ toolCalls: { m1: [{ tool: "bash", task: "K2", is_error: false, exit_code: 0, command: "pytest -q" }] } });

test("off: the default allows every close (no-op default)", () => {
  assertNoOpDefault(rule, [{ hook: "task.close", event: { actor: member("m1"), task: "K1", owner: "m1" } }]);
  assertAllows(callHandler(rule, "task.close", close, passed, "off"));
});
test("test_run: refused with no test run, a failed one, or one on another task", () => {
  assertRefuses(callHandler(rule, "task.close", close, makeState(), "test_run"), /Run the tests/);
  assertRefuses(callHandler(rule, "task.close", close, failed, "test_run"));
  assertRefuses(callHandler(rule, "task.close", close, elsewhere, "test_run"));
});
test("test_run: allowed after a passing test command on this task, and always for the manager", () => {
  assertAllows(callHandler(rule, "task.close", close, passed, "test_run"));
  assertAllows(callHandler(rule, "task.close", makeEvent("task.close", { actor: manager(), task: "K1", owner: "m1" }), makeState(), "test_run"));
});
test("sandbox: the file loads as the kernel loads it", () => {
  assert.equal(loadRuleFile(new URL("./task.verify.ts", import.meta.url)).key, "task.verify");
});

test("scripted trial: the first close is refused by task.verify, the second succeeds after a test", async () => {
  const trial = await runScriptedTrial({
    versionDir: new URL("..", import.meta.url),
    set: { "forum.team.min": 1 }, // one member is enough here; the base's 3 would refuse trial.end
    repoFiles: { "test_ok.sh": "exit 0\n" },
    manager: (t) => {
      if (t.step === 0)
        return call("submit_plan", {
          tasks: [{ title: "Write the file", goal: "x.txt exists", instructions: "Write x.txt.", owner: "m1", collaborators: [], depends_on: [], files: [], labels: [] }],
          team: [{ name: "m1", role_card: "implementer" }],
        });
      if (!t.seen.includes("[K1] closed by m1")) return call("wait", { timeout_sec: 60 });
      return say("Done.");
    },
    members: {
      m1: (t) => {
        if (t.step === 0) return call("write", { path: "x.txt", content: "x\n" });
        if (t.step === 1) return call("close_task", { task: "K1", summary: "Wrote x.txt." });
        if (t.step === 2) return call("bash", { command: "pytest -q || sh test_ok.sh" });
        if (t.step === 3) return call("close_task", { task: "K1", summary: "Wrote x.txt; tests pass." });
        return say("Closed.");
      },
    },
  });
  assert.equal(trial.decisions({ rule: "task.verify", hook: "task.close", effect: "refuse" }).length, 1);
  assert.equal(trial.eventsOf("task_closed").length, 1);
  assert.equal(trial.summary.valid, true);
  assert.equal(trial.summary.rule_errors, 0);
});
```

**Step 4. Add the key to the rulebook.** A missing key is an error, never a default: add `task.verify` under
`forum:` of `decorum/versions/v001-example/rulebook.yaml` with the value you want, here `test_run`:

```yaml
forum:
  # ... every existing key stays as it is ...
  role.tools: enforce         # enforce | ignore
  task.verify: test_run       # off | test_run
```

The same edit as a command, then the rulebook check (schema, completeness, text caps):

```sh
node -e 'const fs = require("fs"), f = process.argv[1]; fs.writeFileSync(f, fs.readFileSync(f, "utf8").replace(/^  role\.tools:.*$/m, (l) => l + "\n  task.verify: test_run       # off | test_run"))' decorum/versions/v001-example/rulebook.yaml
node decorum/kernel/src/main.ts rulebook check --version-dir decorum/versions/v001-example
```

To try a value without editing, add `--set forum.task.verify=test_run` to `rulebook check`. To turn the rule on for
one thread type only, set it under that type in `thread_types` instead (its scope includes `thread_type`).

**Step 5. Record the change** in `manifest.json`: a `summary` and one `changes` entry per difference from the
parent, here the new rule and the new rulebook key:

```sh
node - decorum/versions/v001-example/manifest.json <<'EOF'
const fs = require("fs"), f = process.argv[2], m = JSON.parse(fs.readFileSync(f, "utf8"));
m.summary = "The base rulebook with task.verify: a task closes only after its owner ran a passing test command.";
m.changes = [
  { component: "rule", key: "task.verify", what: "Added task.verify.ts and its test.", why: "Members closed tasks without running the tests that cover them." },
  { component: "rulebook", key: "task.verify", what: "Added forum.task.verify: test_run.", why: "Turns the added rule on; its default off is a no-op." },
];
fs.writeFileSync(f, JSON.stringify(m, null, 2) + "\n");
EOF
```

**Step 6. Run the test.** While you work on the handler, the handler-level tests alone are fast:

```sh
node --test --test-skip-pattern "scripted trial" decorum/versions/v001-example/rules/task.verify.test.ts
```

```sh
node --test decorum/versions/v001-example/rules/task.verify.test.ts
```

**Step 7. Run the gate** until it exits 0 (guide 04):

```sh
decorum/evolver/check.sh decorum/versions/v001-example --workspace --out ../out/check
```

After the gate passes, `git status` in the tree shows changes only inside `decorum/versions/v001-example/`.

## The harness (`decorum/kernel/src/testing.ts`)

**Level 1, the handler.** Build an event and a state view, call one handler with a value, assert on what it returned.

| Function | Use |
|---|---|
| `makeEvent(hook, fields?)` | A frozen event; unset fields default (`actor` is `m1`, a member; lists empty; `thread`, `task`, `approved` null) |
| `member(name)`, `manager()`, `kernel()` | Actors |
| `makeState(init?)` | A frozen state view with working helpers. `init` may set `clock`, `limits`, `plan.tasks`, `members`, `threads`, `posts`, `toolCalls`, `effects`, `decisions`, `requests`, `usage` and `rulebook` (merged over the rulebook of the version the test lies in) |
| `callHandler(rule, hook, event, state, value)` | Calls the handler as the kernel would; returns `{ called, effects, outcome, reason, refusal, deferral, notifications, routing, errors }` |
| `assertAllows`, `assertRefuses(o, reason?)`, `assertDefers(o, approver?)`, `assertNotifies(o, recipients?, text?)`, `assertRoutes(o, routing?)`, `assertNoErrors` | Assertions on an outcome |
| `assertNoOpDefault(rule, cases?)` | Every handler allows under the default, on a default event and on each case given |
| `valuesOf(rule)`, `describeValue(rule, value)`, `resolveValue(rule, event, rulebook)` | Every value to cover; a value's sentence; the value a rule receives under scope |
| `loadRule(factory)`, `loadRuleFile(path)` | Validate the declaration; load the file through the sandbox as the kernel does |

**Level 2, a scripted trial.** `runScriptedTrial({ versionDir, set?, ruleModes?, manager, members?, repoFiles?,
instruction?, wallClockSec?, commitPolicy? })` runs a whole forum trial with scripted agents, no model and no key,
in a scratch repository. A script is a function of the turn `{ agent, role, step, seen, lastResults, made }` that
returns `call(tool, input)`, `calls(...)` or `say(text)`. It decides from what it was sent (`seen` holds every
message in its context, including forum lines such as `[K1] closed by m1: ...`), never from timing. The result has
`events`, `summary`, `decisions({ rule, hook, effect, member, task })`, `ruleErrors()` and `eventsOf(kind)`.

## Common mistakes

- **A default that is not a no-op.** An added rule must allow everything under its default; the gate calls every
  handler under the default on recorded events (step 8). Put the new behaviour behind a non-default value and turn
  it on in the rulebook.
- **Behaviour without `value`.** A handler that acts whatever the value changes the parent's behaviour as soon as
  the file exists; for a changed built-in rule the gate catches it at step 9.
- **Forbidden identifiers.** `Date.now()`, `Math.random()`, `setTimeout`, `async`/`await`: use `state.clock` and
  plain synchronous code.
- **Deferring to a member.** `defer("m2")` is discarded; only `defer(state.manager, ...)` works.
- **An effect the hook does not accept.** `defer` on `tool.call`, `refuse` on `member.idle`: discarded and logged
  as a rule error, which invalidates the trial.
- **Text over the caps.** A `describe` sentence over 200 characters or a thread type description over 300 fails
  the rulebook check; a refusal over 500 characters is cut.
- **Forgetting the rulebook key or the manifest entry.** The rulebook check fails on a missing key; the gate fails on
  a difference `changes` does not name.
- **Throwing on an unusual event.** `event.task` can be null, `state.task(id)` can return null, a member may not
  exist yet. One throw makes the trial invalid; test the edge cases.

## Value changes that trip a built-in test

Some tests of the built-in rules build their state from the version's own `rulebook.yaml` (the default of
`makeState`) and assert a base value in their scope test. Your child copies those tests, so these value changes
alone fail gate step 7 (`rule_tests`), although no rule file changed (checked 2026-12-01; every other single value
change of the base passes; `general.<key>` and `work.<key>` mean the key under that thread type):

| Value change | Failing test (its scope test asserts) | Passes the gate instead |
|---|---|---|
| `forum.task.close: evidence` or `manager` | `task.close.test.ts` (a close with no thread, and one in a `general` thread, gets `self`) | `work.task.close` (the tasks of work threads only); pinning `general` does not help |
| `general.task.close: evidence` or `manager` | the same | `work.task.close` |
| `forum.thread.read: participants` | `thread.read.test.ts` (a `general` thread reads `all`) | the same plus `general.thread.read: all` (example below) |
| `general.thread.read: participants` | the same | `work.thread.read: participants`; or remove `general` and set it under `work`, as `c-star` does |
| `general.thread.create`: any value but `open`, even `manager` | `thread.create.test.ts` (`general` inherits the forum value) | change `forum.thread.create` and leave `general` unset; or set it under `work` |
| `work.thread.tools: no_edit` | `thread.tools.test.ts` (a `work` thread gets `inherit`) | put it under `general` or a new thread type; renaming `work` does not help |

When no way round gives the behaviour you want, update the assertion in your copy of the test and add
`{ component: "rule", key: "<key>" }` to `changes`: a changed test file is a rule change (without the entry step 4
fails with `unlisted_change`). Step 9 still passes, because the rule's `.ts` file is the parent's.

The worked example: a member should read only the threads it is in, everywhere except the general thread.

```sh
decorum/evolver/new_version.sh v000-base v002-values
node -e 'const fs = require("fs"), f = process.argv[1]; fs.writeFileSync(f, fs.readFileSync(f, "utf8").replace(/^  thread\.read: all /m, "  thread.read: participants "))' decorum/versions/v002-values/rulebook.yaml
node -e 'const fs = require("fs"), f = process.argv[1], m = JSON.parse(fs.readFileSync(f, "utf8")); m.summary = "The base rulebook with thread.read: participants outside the general thread."; m.changes = [{ component: "rulebook", key: "thread.read", what: "forum.thread.read: participants; general.thread.read: all.", why: "Members read only the threads they are in; the general thread stays open to all." }]; fs.writeFileSync(f, JSON.stringify(m, null, 2) + "\n")' decorum/versions/v002-values/manifest.json
decorum/evolver/check.sh decorum/versions/v002-values --workspace --out ../out/check-values > ../out/values.txt || test $? -eq 1
grep "FAIL rule_tests: rules/thread.read.test.ts" ../out/values.txt   # the general thread must read "all"
```

Pin the value the test expects under `general`, then the gate exits 0:

```sh
node -e 'const fs = require("fs"), f = process.argv[1]; fs.writeFileSync(f, fs.readFileSync(f, "utf8").replace(/^    thread\.max_members: null  # .*$/m, (l) => l + "\n    thread.read: all"))' decorum/versions/v002-values/rulebook.yaml
decorum/evolver/check.sh decorum/versions/v002-values --workspace --out ../out/check-values
```
