// BR-10 thread.create: handler-level tests (kernel/src/testing.ts level 1), every value and hook, scope, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertDefers, assertRefuses, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, makeState, manager, member, resolveValue, valuesOf } from "../../../kernel/src/testing.ts";
import type { Actor } from "../../../kernel/src/api.ts";
import rule from "./thread.create.ts";

const open = (actor: Actor = member("m1"), approved: { by: string; request: string } | null = null, type = "work") =>
  makeEvent("thread.create", { actor, type, title: "Parser bugs", goal: "Agree the fix", tasks: ["K1"], approved });

test("declaration: forum and thread type, enum manager | request | open, default manager, prevented, thread.create only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "thread.create");
  assert.deepEqual(r.scope, ["forum", "thread_type"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "manager");
  assert.deepEqual(Object.keys(r.on), ["thread.create"]);
  assert.deepEqual(valuesOf(rule), ["manager", "request", "open"]);
  assert.equal(describeValue(rule, "manager"), "Threads: only the manager opens threads; a member's request to open one is refused.");
  assert.equal(describeValue(rule, "request"), "Threads: a member may ask to open a thread; the manager approves or rejects it.");
  assert.equal(describeValue(rule, "open"), "Threads: anyone may open a thread.");
});

test("every value: the manager's and the kernel's threads are allowed with no rule error", () => {
  for (const value of ["manager", "request", "open"]) {
    assertAllows(callHandler(rule, "thread.create", open(manager()), {}, value));
    assertAllows(callHandler(rule, "thread.create", open(kernel()), {}, value));
  }
});

test("manager: a member's thread is refused", () => {
  assertRefuses(callHandler(rule, "thread.create", open(), {}, "manager"), "Only the manager opens work threads. Ask the manager in a post.");
});

test("request: a member's thread is deferred to the manager, then allowed on the approved re-raise", () => {
  const o = callHandler(rule, "thread.create", open(), {}, "request");
  assertDefers(o, "manager");
  assert.equal(o.deferral?.question, 'm1 asks to open the work thread "Parser bugs" (goal: Agree the fix). Open it?');
  assertAllows(callHandler(rule, "thread.create", open(member("m1"), { by: "manager", request: "R2" }), {}, "request"));
});

test("open: a member opens a thread", () => {
  assertAllows(callHandler(rule, "thread.create", open(), {}, "open"));
});

test("scope: the value is resolved with the requested type (R-5)", () => {
  const rb = makeState({ rulebook: { forum: { "thread.create": "open" }, thread_types: { work: { description: "w", auto_open: false, auto_join: false, "thread.create": "manager" } } } }).rulebook;
  assert.equal(resolveValue(rule, open(member("m1"), null, "work"), rb), "manager");
  assert.equal(resolveValue(rule, open(member("m1"), null, "general"), rb), "open");
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./thread.create.ts", import.meta.url));
  assert.equal(s.key, "thread.create");
  assertRefuses(callHandler(s, "thread.create", open(), {}, "manager"), /Only the manager opens work threads/);
  assertDefers(callHandler(s, "thread.create", open(), {}, "request"), "manager");
  assertAllows(callHandler(s, "thread.create", open(), {}, "open"));
});
