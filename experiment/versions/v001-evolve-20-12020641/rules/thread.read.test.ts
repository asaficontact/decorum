// BR-15 thread.read: handler-level tests (kernel/src/testing.ts level 1), every value and hook, scope, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, makeState, manager, member, resolveValue, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import type { Actor } from "../../../kernel/src/api.ts";
import rule from "./thread.read.ts";

const state: StateInit = { threads: [{ id: "T2", type: "work", owner: "m3", participants: ["m3", "m1"] }] };
const read = (actor: Actor) => makeEvent("thread.read", { actor, thread: { id: "T2", type: "work" } });
const REASON = "T2 is read by its participants and the manager. Ask the manager to add you.";

test("declaration: forum and thread type, enum all | participants, default all, prevented, thread.read only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "thread.read");
  assert.deepEqual(r.scope, ["forum", "thread_type"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "all");
  assert.deepEqual(Object.keys(r.on), ["thread.read"]);
  assert.deepEqual(valuesOf(rule), ["all", "participants"]);
  assert.equal(describeValue(rule, "all"), "Reading: anyone may read these threads.");
  assert.equal(describeValue(rule, "participants"), "Reading: a thread is read by its participants and the manager.");
});

test("all: a non-participant reads", () => {
  assertAllows(callHandler(rule, "thread.read", read(member("m2")), state, "all"));
});

test("participants: a non-participant is refused; a participant, the owner and the manager read", () => {
  assertRefuses(callHandler(rule, "thread.read", read(member("m2")), state, "participants"), REASON);
  assertAllows(callHandler(rule, "thread.read", read(member("m1")), state, "participants"));
  assertAllows(callHandler(rule, "thread.read", read(member("m3")), { threads: [{ id: "T2", type: "work", owner: "m3", participants: [] }] }, "participants"));
  assertAllows(callHandler(rule, "thread.read", read(manager()), state, "participants"));
});

test("participants: an unknown thread is refused to a member (the kernel reports unknown ids before raising)", () => {
  assertRefuses(callHandler(rule, "thread.read", read(member("m1")), {}, "participants"), REASON);
});

test("scope: a thread type's value overrides the forum value (R-5, R-8b)", () => {
  const rb = makeState({ rulebook: { thread_types: { work: { description: "w", auto_open: false, auto_join: false, "thread.read": "participants" } } } }).rulebook;
  assert.equal(resolveValue(rule, read(member("m2")), rb), "participants");
  assert.equal(resolveValue(rule, makeEvent("thread.read", { actor: member("m2"), thread: { id: "T1", type: "general" } }), rb), "all");
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./thread.read.ts", import.meta.url));
  assert.equal(s.key, "thread.read");
  assertRefuses(callHandler(s, "thread.read", read(member("m2")), state, "participants"), REASON);
  assertAllows(callHandler(s, "thread.read", read(member("m2")), state, "all"));
});
