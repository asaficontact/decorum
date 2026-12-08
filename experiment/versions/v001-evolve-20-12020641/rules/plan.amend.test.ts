// BR-5 plan.amend: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertDefers, assertRefuses, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, manager, member, valuesOf } from "../../../kernel/src/testing.ts";
import type { Actor, PlanChange } from "../../../kernel/src/api.ts";
import rule from "./plan.amend.ts";

const REFUSAL = "Only the manager changes the plan. Ask the manager in a post.";
const CHANGES: readonly [PlanChange, RegExp][] = [
  [{ kind: "add_task", task: { id: "K4", title: "Add a test", goal: "g", instructions: "", owner: null, collaborators: [], depends_on: [], files: [], labels: [] } }, /^m1 proposes a new task "Add a test"\. Add it to the plan\?$/],
  [{ kind: "update_task", task: "K2", fields: { goal: "new goal", files: ["src/a.ts"] } }, /^m1 proposes to change K2 \(goal, files\)\. Accept the change\?$/],
  [{ kind: "cancel_task", task: "K2", reason: "Duplicate of K3" }, /^m1 proposes to cancel K2 \(reason: Duplicate of K3\)\. Cancel it\?$/],
  [{ kind: "reopen_task", task: "K1", reason: "The test fails" }, /^m1 proposes to reopen K1 \(reason: The test fails\)\. Reopen it\?$/],
  [{ kind: "add_member", member: { name: "m7", role_card: "tester", persona: null } }, /^m1 proposes to add the member m7 to the team\. Add it\?$/],
];
const amend = (change: PlanChange, actor: Actor = member("m1"), approved: { by: string; request: string } | null = null) =>
  makeEvent("plan.amend", { actor, change, approved });

test("declaration: forum enum manager | propose | any, default manager, prevented, plan.amend only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "plan.amend");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "manager");
  assert.deepEqual(Object.keys(r.on), ["plan.amend"]);
  assert.deepEqual(valuesOf(rule), ["manager", "propose", "any"]);
  assert.equal(describeValue(rule, "manager"), "Plan changes: only the manager changes the plan; a member's change is refused.");
  assert.equal(describeValue(rule, "propose"), "Plan changes: a member's change to the plan is sent to the manager, who approves or rejects it.");
  assert.equal(describeValue(rule, "any"), "Plan changes: anyone may change the plan.");
});

test("every value: the manager's and the kernel's changes are allowed with no effect and no rule error", () => {
  for (const value of ["manager", "propose", "any"])
    for (const [change] of CHANGES) {
      assertAllows(callHandler(rule, "plan.amend", amend(change, manager()), {}, value));
      assertAllows(callHandler(rule, "plan.amend", amend(change, kernel()), {}, value));
    }
});

test("manager: a member's change of every kind is refused", () => {
  for (const [change] of CHANGES) assertRefuses(callHandler(rule, "plan.amend", amend(change), {}, "manager"), REFUSAL);
});

test("propose: a member's change of every kind is deferred to the manager with a question naming the change", () => {
  for (const [change, question] of CHANGES) {
    const o = callHandler(rule, "plan.amend", amend(change), {}, "propose");
    assertDefers(o, "manager");
    assert.match(o.deferral?.question ?? "", question);
  }
});

test("propose: on the approved re-raise the change is allowed", () => {
  for (const [change] of CHANGES) assertAllows(callHandler(rule, "plan.amend", amend(change, member("m1"), { by: "manager", request: "R1" }), {}, "propose"));
});

test("any: a member's change is allowed", () => {
  for (const [change] of CHANGES) assertAllows(callHandler(rule, "plan.amend", amend(change), {}, "any"));
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./plan.amend.ts", import.meta.url));
  assert.equal(s.key, "plan.amend");
  assertDefers(callHandler(s, "plan.amend", amend(CHANGES[0]![0]), {}, "propose"), "manager");
  assertRefuses(callHandler(s, "plan.amend", amend(CHANGES[0]![0]), {}, "manager"), REFUSAL);
  assertAllows(callHandler(s, "plan.amend", amend(CHANGES[0]![0]), {}, "any"));
});
