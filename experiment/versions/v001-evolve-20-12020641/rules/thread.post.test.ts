// BR-16 thread.post: handler-level tests (kernel/src/testing.ts level 1), every value and hook, scope, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, makeState, manager, member, resolveValue, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import type { Actor } from "../../../kernel/src/api.ts";
import rule from "./thread.post.ts";

const state: StateInit = { threads: [{ id: "T2", type: "work", owner: "m3", participants: ["m3", "m1"] }] };
const post = (actor: Actor) => makeEvent("thread.post", { actor, thread: { id: "T2", type: "work" }, text: "Looks done.", mentions: [], kind: "note" });
const REASON = "T2 takes posts from its participants only. Post in a thread you take part in.";

test("declaration: forum and thread type, enum all | participants, default all, prevented, thread.post only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "thread.post");
  assert.deepEqual(r.scope, ["forum", "thread_type"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "all");
  assert.deepEqual(Object.keys(r.on), ["thread.post"]);
  assert.deepEqual(valuesOf(rule), ["all", "participants"]);
  assert.equal(describeValue(rule, "all"), "Posting: anyone may post in these threads.");
  assert.equal(describeValue(rule, "participants"), "Posting: a thread takes posts from its participants only.");
});

test("all: a non-participant posts", () => {
  assertAllows(callHandler(rule, "thread.post", post(member("m2")), state, "all"));
  assertAllows(callHandler(rule, "thread.post", post(manager()), state, "all"));
});

test("participants: a non-participant is refused, the manager included; a participant and the owner post", () => {
  assertRefuses(callHandler(rule, "thread.post", post(member("m2")), state, "participants"), REASON);
  assertRefuses(callHandler(rule, "thread.post", post(manager()), state, "participants"), REASON);
  assertAllows(callHandler(rule, "thread.post", post(member("m1")), state, "participants"));
  assertAllows(callHandler(rule, "thread.post", post(member("m3")), { threads: [{ id: "T2", type: "work", owner: "m3", participants: [] }] }, "participants"));
  assertAllows(callHandler(rule, "thread.post", post(manager()), { threads: [{ id: "T2", type: "work", owner: "manager", participants: ["manager"] }] }, "participants"));
});

test("scope: a thread type's value overrides the forum value (R-5, R-8b)", () => {
  const rb = makeState({ rulebook: { forum: { "thread.post": "participants" }, thread_types: { general: { description: "g", auto_open: true, auto_join: true, "thread.post": "all" } } } }).rulebook;
  assert.equal(resolveValue(rule, post(member("m2")), rb), "participants");
  assert.equal(resolveValue(rule, makeEvent("thread.post", { actor: member("m2"), thread: { id: "T1", type: "general" } }), rb), "all");
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./thread.post.ts", import.meta.url));
  assert.equal(s.key, "thread.post");
  assertRefuses(callHandler(s, "thread.post", post(member("m2")), state, "participants"), REASON);
  assertAllows(callHandler(s, "thread.post", post(member("m2")), state, "all"));
});
