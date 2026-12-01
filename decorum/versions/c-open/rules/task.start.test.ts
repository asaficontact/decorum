// BR-7 task.start: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, valuesOf } from "../../../kernel/src/testing.ts";
import rule from "./task.start.ts";

const start = (open: string[]) => makeEvent("task.start", { actor: kernel(), task: "K3", member: "m1", open_dependencies: open });

test("declaration: forum enum any | deps_done, default any, prevented, task.start only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "task.start");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "any");
  assert.deepEqual(Object.keys(r.on), ["task.start"]);
  assert.deepEqual(valuesOf(rule), ["any", "deps_done"]);
  assert.equal(describeValue(rule, "any"), "Starting: a task starts as soon as its owner is free.");
  assert.equal(describeValue(rule, "deps_done"), "Starting: a task starts only when every task it depends on is closed or cancelled.");
});

test("any: a task starts with open dependencies", () => {
  assertAllows(callHandler(rule, "task.start", start(["K1", "K2"]), {}, "any"));
});

test("deps_done: refused while a dependency is open, listing them; allowed when none is open", () => {
  assertRefuses(callHandler(rule, "task.start", start(["K1", "K2"]), {}, "deps_done"), "K3 starts only when every task it depends on is closed or cancelled; still open: K1, K2.");
  assertAllows(callHandler(rule, "task.start", start([]), {}, "deps_done"));
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./task.start.ts", import.meta.url));
  assert.equal(s.key, "task.start");
  assertRefuses(callHandler(s, "task.start", start(["K1"]), {}, "deps_done"), /still open: K1\.$/);
  assertAllows(callHandler(s, "task.start", start(["K1"]), {}, "any"));
});
