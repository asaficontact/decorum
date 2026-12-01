// BR-8 task.close: handler-level tests (kernel/src/testing.ts level 1), every value and hook, scope, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertDefers, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, makeState, manager, member, resolveValue, valuesOf } from "../../../kernel/src/testing.ts";
import type { Actor, ThreadRef } from "../../../kernel/src/api.ts";
import rule from "./task.close.ts";

const NOT_OWNER = "Only the task's owner or the manager can close it.";
const NO_EVIDENCE = "Give the commands you ran to check the work and what they printed (at least a line).";
const EVIDENCE = "pytest -q tests/test_a.py: 12 passed in 0.4s";
const close = (actor: Actor = member("m1"), evidence: string | null = null, approved: { by: string; request: string } | null = null, thread: ThreadRef | null = null) =>
  makeEvent("task.close", { actor, task: "K1", owner: "m1", summary: "Done.", evidence, approved, thread });

test("declaration: forum and thread type, enum self | evidence | manager, default self, prevented, the sentences of P1 03 5.1", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "task.close");
  assert.deepEqual(r.scope, ["forum", "thread_type"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "self");
  assert.deepEqual(Object.keys(r.on), ["task.close"]);
  assert.deepEqual(valuesOf(rule), ["self", "evidence", "manager"]);
  assert.equal(describeValue(rule, "self"), "Closing: an owner closes its own task with a summary.");
  assert.equal(describeValue(rule, "evidence"), "Closing: a task closes only with evidence: the commands run to check the work and what they printed.");
  assert.equal(describeValue(rule, "manager"), "Closing: only the manager closes a task; an owner's close is sent to the manager for approval.");
});

test("every value: a member that does not own the task is refused", () => {
  for (const value of ["self", "evidence", "manager"]) {
    assertRefuses(callHandler(rule, "task.close", close(member("m2"), EVIDENCE), {}, value), NOT_OWNER);
    assertRefuses(callHandler(rule, "task.close", makeEvent("task.close", { actor: member("m2"), task: "K1", owner: null, summary: "x", evidence: EVIDENCE }), {}, value), NOT_OWNER);
  }
});

test("self: the owner and the manager close without evidence", () => {
  assertAllows(callHandler(rule, "task.close", close(), {}, "self"));
  assertAllows(callHandler(rule, "task.close", close(manager()), {}, "self"));
});

test("evidence: refused without evidence of at least 20 characters after trimming (owner and manager alike, as 5.1)", () => {
  assertRefuses(callHandler(rule, "task.close", close(), {}, "evidence"), NO_EVIDENCE);
  assertRefuses(callHandler(rule, "task.close", close(member("m1"), "ran the tests"), {}, "evidence"), NO_EVIDENCE);
  assertRefuses(callHandler(rule, "task.close", close(member("m1"), `   ${"x".repeat(19)}   `), {}, "evidence"), NO_EVIDENCE);
  assertRefuses(callHandler(rule, "task.close", close(manager()), {}, "evidence"), NO_EVIDENCE);
  assertAllows(callHandler(rule, "task.close", close(member("m1"), "x".repeat(20)), {}, "evidence"));
  assertAllows(callHandler(rule, "task.close", close(member("m1"), EVIDENCE), {}, "evidence"));
  assertAllows(callHandler(rule, "task.close", close(manager(), EVIDENCE), {}, "evidence"));
});

test("manager: the owner's close is deferred to the manager; the approved re-raise and the manager's own close are allowed", () => {
  const o = callHandler(rule, "task.close", close(), {}, "manager");
  assertDefers(o, "manager");
  assert.equal(o.deferral?.question, "Close K1?");
  assertAllows(callHandler(rule, "task.close", close(member("m1"), null, { by: "manager", request: "R1" }), {}, "manager"));
  assertAllows(callHandler(rule, "task.close", close(manager()), {}, "manager"));
});

test("scope: a thread type's value overrides the forum value for the tasks of its threads (R-5)", () => {
  const rb = makeState({ rulebook: { thread_types: { work: { description: "w", auto_open: false, auto_join: false, "task.close": "evidence" } } } }).rulebook;
  assert.equal(resolveValue(rule, close(member("m1"), null, null, { id: "T2", type: "work" }), rb), "evidence");
  assert.equal(resolveValue(rule, close(member("m1"), null, null, { id: "T1", type: "general" }), rb), "self");
  assert.equal(resolveValue(rule, close(), rb), "self");
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./task.close.ts", import.meta.url));
  assert.equal(s.key, "task.close");
  assertRefuses(callHandler(s, "task.close", close(), {}, "evidence"), NO_EVIDENCE);
  assertDefers(callHandler(s, "task.close", close(), {}, "manager"), "manager");
  assertAllows(callHandler(s, "task.close", close(), {}, "self"));
});
