// BR-6 task.assign: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, manager, member, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import type { Actor } from "../../../kernel/src/api.ts";
import rule from "./task.assign.ts";

const state: StateInit = {
  plan: {
    revision: 1,
    submitted: true,
    tasks: [
      { id: "K1", state: "pending", owner: null },
      { id: "K2", state: "pending", owner: "m2" },
      { id: "K3", state: "in_progress", owner: null },
      { id: "K4", state: "closed", owner: "m2" },
    ],
  },
  members: [{ name: "m1", state: "idle" }, { name: "m2", state: "working" }],
};
const claim = (task: string, actor: Actor = member("m1"), assignee = actor.name) =>
  makeEvent("task.assign", { actor, task, assignee, previous_owner: null, claim: true });
const assign = (task: string, assignee: string, actor: Actor = manager()) =>
  makeEvent("task.assign", { actor, task, assignee, previous_owner: null, claim: false });

test("declaration: forum enum manager | self_claim, default manager, prevented, task.assign only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "task.assign");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "manager");
  assert.deepEqual(Object.keys(r.on), ["task.assign"]);
  assert.deepEqual(valuesOf(rule), ["manager", "self_claim"]);
  assert.equal(describeValue(rule, "manager"), "Assignment: the manager assigns every task; members do not claim tasks.");
  assert.equal(describeValue(rule, "self_claim"), "Assignment: a member may claim a pending task that has no owner; the manager assigns the others.");
});

test("every value: the manager's and the kernel's assignments are allowed, whatever the task's state", () => {
  for (const value of ["manager", "self_claim"])
    for (const task of ["K1", "K2", "K3"]) {
      assertAllows(callHandler(rule, "task.assign", assign(task, "m1"), state, value));
      assertAllows(callHandler(rule, "task.assign", assign(task, "m1", kernel()), state, value));
    }
});

test("manager: a member's claim is refused, even of a free pending task", () => {
  assertRefuses(callHandler(rule, "task.assign", claim("K1"), state, "manager"), "The manager assigns every task; members do not claim tasks. Ask the manager for K1.");
});

test("self_claim: a member claims a pending task that has no owner", () => {
  assertAllows(callHandler(rule, "task.assign", claim("K1"), state, "self_claim"));
});

test("self_claim: any other claim is refused, naming why", () => {
  assertRefuses(callHandler(rule, "task.assign", claim("K2"), state, "self_claim"), "K2 already has an owner (m2). Claim a pending task that has no owner.");
  assertRefuses(callHandler(rule, "task.assign", claim("K3"), state, "self_claim"), "K3 is in_progress, not pending. Claim a pending task that has no owner.");
  assertRefuses(callHandler(rule, "task.assign", claim("K4"), state, "self_claim"), /K4 is closed, not pending/);
  assertRefuses(callHandler(rule, "task.assign", claim("K9"), state, "self_claim"), /K9 is not a task of the plan/);
  assertRefuses(callHandler(rule, "task.assign", claim("K1", member("m1"), "m2"), state, "self_claim"), /claims a task only for itself/);
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./task.assign.ts", import.meta.url));
  assert.equal(s.key, "task.assign");
  assertRefuses(callHandler(s, "task.assign", claim("K1"), state, "manager"), /members do not claim tasks/);
  assertAllows(callHandler(s, "task.assign", claim("K1"), state, "self_claim"));
});
