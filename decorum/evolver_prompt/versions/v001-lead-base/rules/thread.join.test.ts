// BR-14 thread.join: handler-level tests (kernel/src/testing.ts level 1), every value and hook, scope, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertDefers, assertRefuses, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, manager, member, valuesOf } from "../../../kernel/src/testing.ts";
import type { Actor, JoinCause } from "../../../kernel/src/api.ts";
import rule from "./thread.join.ts";

const T2 = { id: "T2", type: "work" };
const join = (cause: JoinCause, actor: Actor = member("m1"), who = actor.name, approved: { by: string; request: string } | null = null) =>
  makeEvent("thread.join", { actor, thread: T2, member: who, cause, approved });
const VALUES = ["assigned", "request", "open"];

test("declaration: thread type only, enum assigned | request | open, default assigned, prevented, thread.join only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "thread.join");
  assert.deepEqual(r.scope, ["thread_type"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "assigned");
  assert.deepEqual(Object.keys(r.on), ["thread.join"]);
  assert.deepEqual(valuesOf(rule), VALUES);
  assert.equal(describeValue(rule, "assigned"), "Joining: an agent joins a thread of this type only by being assigned one of its tasks.");
  assert.equal(describeValue(rule, "request"), "Joining: an agent may ask to join a thread of this type with join_thread; the manager approves or rejects it.");
  assert.equal(describeValue(rule, "open"), "Joining: anyone may join a thread of this type.");
});

test("every value: joins with cause assignment and auto are allowed", () => {
  for (const value of VALUES) {
    assertAllows(callHandler(rule, "thread.join", join("assignment", manager(), "m1"), {}, value));
    assertAllows(callHandler(rule, "thread.join", join("auto", kernel(), "m1"), {}, value));
  }
});

test("every value: the manager's own self and post joins are allowed with no rule error", () => {
  for (const value of VALUES) {
    assertAllows(callHandler(rule, "thread.join", join("self", manager()), {}, value));
    assertAllows(callHandler(rule, "thread.join", join("post", manager()), {}, value));
  }
});

test("assigned: a member's self join and post join are refused", () => {
  const reason = "An agent joins T2 (work) only by being assigned one of its tasks. Ask the manager.";
  assertRefuses(callHandler(rule, "thread.join", join("self"), {}, "assigned"), reason);
  assertRefuses(callHandler(rule, "thread.join", join("post"), {}, "assigned"), reason);
});

test("request: a self join is deferred to the manager and allowed on the approved re-raise; a post join is refused", () => {
  const o = callHandler(rule, "thread.join", join("self"), {}, "request");
  assertDefers(o, "manager");
  assert.equal(o.deferral?.question, "m1 asks to join T2 (work). Let it join?");
  assertAllows(callHandler(rule, "thread.join", join("self", member("m1"), "m1", { by: "manager", request: "R3" }), {}, "request"));
  assertRefuses(
    callHandler(rule, "thread.join", join("post"), {}, "request"),
    "Posting does not make you a participant of T2 (work): ask to join it with join_thread, and the manager approves or rejects it.",
  );
});

test("open: a member's self join and post join are allowed", () => {
  assertAllows(callHandler(rule, "thread.join", join("self"), {}, "open"));
  assertAllows(callHandler(rule, "thread.join", join("post"), {}, "open"));
});

test("scope: thread type only, so the rule is not called for an event with no thread (R-8a)", () => {
  const o = callHandler(rule, "thread.join", makeEvent("thread.join", { actor: member("m1"), thread: null, member: "m1", cause: "self" }), {}, "assigned");
  assert.equal(o.called, false);
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./thread.join.ts", import.meta.url));
  assert.equal(s.key, "thread.join");
  assertRefuses(callHandler(s, "thread.join", join("self"), {}, "assigned"), /only by being assigned/);
  assertDefers(callHandler(s, "thread.join", join("self"), {}, "request"), "manager");
  assertAllows(callHandler(s, "thread.join", join("self"), {}, "open"));
});
