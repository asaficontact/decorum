// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
// Limits of task.verify: it sees the first 200 characters of a command and the last 200 tool calls, and it
// trusts is_error.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  assertAllows,
  assertNoOpDefault,
  assertRefuses,
  call,
  callHandler,
  makeEvent,
  makeState,
  manager,
  member,
  runScriptedTrial,
  say,
} from "../../../kernel/src/testing.ts";
import rule from "./task.verify.ts";

const close = makeEvent("task.close", { actor: member("m1"), task: "K1", owner: "m1", summary: "Done.", evidence: null });
const tested = makeState({ toolCalls: { m1: [{ tool: "bash", task: "K1", is_error: false, exit_code: 0, command: "pytest -q tests/test_app.py" }] } });
const failed = makeState({ toolCalls: { m1: [{ tool: "bash", task: "K1", is_error: true, exit_code: 1, command: "pytest -q" }] } });

test("off: the default allows every close (no-op default, R-3)", () => {
  assertNoOpDefault(rule, [{ hook: "task.close", event: { actor: member("m1"), task: "K1", owner: "m1" } }]);
  assertAllows(callHandler(rule, "task.close", close, makeState(), "off"));
});
test("test_run: refused with no test run, or a failed one", () => {
  assertRefuses(callHandler(rule, "task.close", close, makeState(), "test_run"), /Run the tests/);
  assertRefuses(callHandler(rule, "task.close", close, failed, "test_run"));
});
test("test_run: allowed after a passing test command on this task", () => {
  assertAllows(callHandler(rule, "task.close", close, tested, "test_run"));
});
test("test_run: the manager's close is allowed", () => {
  assertAllows(callHandler(rule, "task.close", makeEvent("task.close", { actor: manager(), task: "K1", owner: "m1" }), makeState(), "test_run"));
});

test("scripted trial: the first close is refused by task.verify, the second succeeds after a test", async () => {
  const trial = await runScriptedTrial({
    versionDir: new URL("..", import.meta.url),
    set: { "forum.task.verify": "test_run", "forum.team.min": 1 },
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
  const refusals = trial.decisions({ rule: "task.verify", hook: "task.close", effect: "refuse" });
  assert.equal(refusals.length, 1);
  assert.equal(trial.eventsOf("task_closed").length, 1);
  assert.equal(trial.summary.valid, true);
  assert.equal(trial.summary.rule_errors, 0);
});
