// BR-19 thread.max_members: handler-level tests (kernel/src/testing.ts level 1), every value and hook, scope, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, manager, member, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import type { JoinCause } from "../../../kernel/src/api.ts";
import rule from "./thread.max_members.ts";

const thread = (participants: string[]): StateInit => ({ threads: [{ id: "T2", type: "work", owner: "manager", participants }] });
const join = (who: string, cause: JoinCause = "self") =>
  makeEvent("thread.join", { actor: cause === "self" || cause === "post" ? member(who) : cause === "auto" ? kernel() : manager(), thread: { id: "T2", type: "work" }, member: who, cause });

test("declaration: thread type only, int >= 1 or null, default null, prevented, thread.join only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "thread.max_members");
  assert.deepEqual(r.scope, ["thread_type"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, null);
  assert.deepEqual(r.value, { kind: "int", min: 1, max: null, nullable: true });
  assert.deepEqual(Object.keys(r.on), ["thread.join"]);
  assert.deepEqual(valuesOf(rule), [1, null]);
  assert.equal(describeValue(rule, null), "Thread size: a thread of this type takes any number of participants.");
  assert.equal(describeValue(rule, 1), "Thread size: a thread of this type has at most 1 participant besides its owner.");
  assert.equal(describeValue(rule, 3), "Thread size: a thread of this type has at most 3 participants besides its owner.");
});

test("null: any number of participants", () => {
  assertAllows(callHandler(rule, "thread.join", join("m9"), thread(["manager", "m1", "m2", "m3", "m4", "m5"]), null));
});

test("1: a join past one participant besides the owner is refused, for every cause", () => {
  for (const cause of ["self", "post", "assignment", "auto"] as const)
    assertRefuses(
      callHandler(rule, "thread.join", join("m2", cause), thread(["manager", "m1"]), 1),
      "T2 is full: a work thread has at most 1 participant besides its owner, and it has 1.",
    );
});

test("1: the first participant besides the owner joins; the owner and a participant rejoining do not count", () => {
  assertAllows(callHandler(rule, "thread.join", join("m1"), thread(["manager"]), 1));
  assertAllows(callHandler(rule, "thread.join", join("m1", "assignment"), thread([]), 1));
  assertAllows(callHandler(rule, "thread.join", join("m1"), thread(["manager", "m1"]), 1));
  assertAllows(callHandler(rule, "thread.join", join("manager", "assignment"), thread(["m1"]), 1));
});

test("3: refused at three participants besides the owner, allowed below", () => {
  assertRefuses(callHandler(rule, "thread.join", join("m4"), thread(["manager", "m1", "m2", "m3"]), 3), /at most 3 participants besides its owner, and it has 3\./);
  assertAllows(callHandler(rule, "thread.join", join("m3"), thread(["manager", "m1", "m2"]), 3));
});

test("scope: thread type only, so the rule is not called for an event with no thread (R-8a)", () => {
  const o = callHandler(rule, "thread.join", makeEvent("thread.join", { actor: member("m1"), thread: null, member: "m1", cause: "self" }), {}, 1);
  assert.equal(o.called, false);
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./thread.max_members.ts", import.meta.url));
  assert.equal(s.key, "thread.max_members");
  assert.equal(s.default, null);
  assertRefuses(callHandler(s, "thread.join", join("m2"), thread(["manager", "m1"]), 1), /T2 is full/);
  assertAllows(callHandler(s, "thread.join", join("m2"), thread(["manager", "m1"]), null));
});
