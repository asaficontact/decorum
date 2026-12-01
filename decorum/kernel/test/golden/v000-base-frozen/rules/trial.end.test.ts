// BR-12 trial.end: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, manager, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import rule from "./trial.end.ts";

const state: StateInit = {
  plan: { revision: 2, submitted: true, tasks: [{ id: "K1", state: "closed" }, { id: "K2", state: "in_progress" }, { id: "K3", state: "pending" }, { id: "K4", state: "cancelled" }] },
};
const end = (open: string[]) => makeEvent("trial.end", { actor: manager(), open_tasks: open });

test("declaration: forum enum manager | all_tasks_closed, default manager, prevented, trial.end only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "trial.end");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "manager");
  assert.deepEqual(Object.keys(r.on), ["trial.end"]);
  assert.deepEqual(valuesOf(rule), ["manager", "all_tasks_closed"]);
  assert.equal(describeValue(rule, "manager"), "Ending: the manager decides when the trial ends.");
  assert.equal(describeValue(rule, "all_tasks_closed"), "Ending: the trial ends only when every task is closed or cancelled.");
});

test("manager: the manager ends the trial with tasks still open", () => {
  assertAllows(callHandler(rule, "trial.end", end(["K2", "K3"]), state, "manager"));
});

test("all_tasks_closed: refused while a task is open, listing each with its state; allowed when none is", () => {
  assertRefuses(
    callHandler(rule, "trial.end", end(["K2", "K3"]), state, "all_tasks_closed"),
    "The trial ends only when every task is closed or cancelled. Still open: K2 (in_progress), K3 (pending). Close or cancel each before ending.",
  );
  assertRefuses(callHandler(rule, "trial.end", end(["K9"]), state, "all_tasks_closed"), /Still open: K9\./);
  assertAllows(callHandler(rule, "trial.end", end([]), state, "all_tasks_closed"));
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./trial.end.ts", import.meta.url));
  assert.equal(s.key, "trial.end");
  assertRefuses(callHandler(s, "trial.end", end(["K3"]), state, "all_tasks_closed"), /Still open: K3 \(pending\)/);
  assertAllows(callHandler(s, "trial.end", end(["K3"]), state, "manager"));
});
