// BR-18 thread.tools: handler-level tests (kernel/src/testing.ts level 1), every value and hook, scope, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, makeState, manager, member, resolveValue, valuesOf } from "../../../kernel/src/testing.ts";
import type { Actor, ThreadRef } from "../../../kernel/src/api.ts";
import rule from "./thread.tools.ts";

const REVIEW: ThreadRef = { id: "T4", type: "review" };
const call = (tool: string, actor: Actor = member("m1"), thread: ThreadRef | null = REVIEW) =>
  makeEvent("tool.call", { actor, thread, task: "K2", tool, input: {}, paths: tool === "bash" ? [] : ["src/a.ts"], mutating: tool === "write" || tool === "edit" });
const REASON = "A member working on a task of a review thread (T4) does not write or edit files. Report the change you want in the thread instead.";

test("declaration: thread type only, enum inherit | no_edit, default inherit, prevented, tool.call only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "thread.tools");
  assert.deepEqual(r.scope, ["thread_type"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "inherit");
  assert.deepEqual(Object.keys(r.on), ["tool.call"]);
  assert.deepEqual(valuesOf(rule), ["inherit", "no_edit"]);
  assert.equal(describeValue(rule, "inherit"), "Tools: a member working on a task of this thread type uses every tool its role allows.");
  assert.equal(describeValue(rule, "no_edit"), "Tools: a member working on a task of this thread type does not write or edit files.");
});

test("inherit: a member writes and edits", () => {
  assertAllows(callHandler(rule, "tool.call", call("write"), {}, "inherit"));
  assertAllows(callHandler(rule, "tool.call", call("edit"), {}, "inherit"));
});

test("no_edit: a member's write and edit are refused; its other tools are allowed (bash is not seen)", () => {
  assertRefuses(callHandler(rule, "tool.call", call("write"), {}, "no_edit"), REASON);
  assertRefuses(callHandler(rule, "tool.call", call("edit"), {}, "no_edit"), REASON);
  for (const tool of ["read", "grep", "bash", "post"]) assertAllows(callHandler(rule, "tool.call", call(tool), {}, "no_edit"));
});

test("no_edit: the manager is never refused; with no current-task thread the rule is not called (R-6, R-8a)", () => {
  assertAllows(callHandler(rule, "tool.call", call("write", manager()), {}, "no_edit"));
  assert.equal(callHandler(rule, "tool.call", call("write", manager(), null), {}, "no_edit").called, false);
  assert.equal(callHandler(rule, "tool.call", call("write", member("m1"), null), {}, "no_edit").called, false);
});

test("scope: the value is the one of the current task's thread type (R-5, R-6)", () => {
  const rb = makeState({ rulebook: { thread_types: { review: { description: "r", auto_open: false, auto_join: false, "thread.tools": "no_edit" } } } }).rulebook;
  assert.equal(resolveValue(rule, call("write"), rb), "no_edit");
  assert.equal(resolveValue(rule, call("write", member("m1"), { id: "T2", type: "work" }), rb), "inherit");
  assert.equal(resolveValue(rule, call("write", member("m1"), null), rb), undefined);
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./thread.tools.ts", import.meta.url));
  assert.equal(s.key, "thread.tools");
  assertRefuses(callHandler(s, "tool.call", call("edit"), {}, "no_edit"), REASON);
  assertAllows(callHandler(s, "tool.call", call("edit"), {}, "inherit"));
});
