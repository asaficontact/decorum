// BR-1 manager.edits: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, manager, member, valuesOf } from "../../../kernel/src/testing.ts";
import rule from "./manager.edits.ts";

const REASON = "The manager does not write or edit files. Assign the change to a member.";
const call = (actor = manager(), tool = "write") =>
  makeEvent("tool.call", { actor, tool, input: { path: "src/a.ts" }, paths: tool === "bash" ? [] : ["src/a.ts"], mutating: tool === "write" || tool === "edit" });

test("declaration: forum bool, default false, prevented, tool.call only, one sentence per value", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "manager.edits");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, false);
  assert.deepEqual(Object.keys(r.on), ["tool.call"]);
  assert.deepEqual(valuesOf(rule), [true, false]);
  assert.equal(describeValue(rule, false), "Editing: the manager does not write or edit files; it assigns every change to a member.");
  assert.equal(describeValue(rule, true), "Editing: the manager may write and edit files itself.");
});

test("false: the manager's write and edit are refused with the BR-1 reason", () => {
  assertRefuses(callHandler(rule, "tool.call", call(manager(), "write"), {}, false), REASON);
  assertRefuses(callHandler(rule, "tool.call", call(manager(), "edit"), {}, false), REASON);
});

test("false: the manager's other tools and every member call are allowed (bash is not seen)", () => {
  for (const tool of ["read", "bash", "grep", "post", "submit_plan"]) assertAllows(callHandler(rule, "tool.call", call(manager(), tool), {}, false));
  for (const tool of ["write", "edit", "bash"]) assertAllows(callHandler(rule, "tool.call", call(member("m1"), tool), {}, false));
});

test("true: the manager writes and edits", () => {
  assertAllows(callHandler(rule, "tool.call", call(manager(), "write"), {}, true));
  assertAllows(callHandler(rule, "tool.call", call(manager(), "edit"), {}, true));
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./manager.edits.ts", import.meta.url));
  assert.equal(s.key, "manager.edits");
  assert.equal(s.default, false);
  assertRefuses(callHandler(s, "tool.call", call(manager(), "edit"), {}, false), REASON);
  assertAllows(callHandler(s, "tool.call", call(manager(), "edit"), {}, true));
});
