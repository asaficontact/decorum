// BR-13 role.tools: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, manager, member, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import type { Actor } from "../../../kernel/src/api.ts";
import rule from "./role.tools.ts";

const state: StateInit = {
  members: [
    { name: "m1", role_card: { name: "reviewer", tools: "no_edit", thread_types: [] } },
    { name: "m2", role_card: { name: "implementer", tools: "inherit", thread_types: [] } },
    { name: "m3", role_card: null },
  ],
};
const call = (tool: string, actor: Actor = member("m1")) =>
  makeEvent("tool.call", { actor, tool, input: {}, paths: tool === "bash" ? [] : ["src/a.ts"], mutating: tool === "write" || tool === "edit" });
const REASON = "Your role card (reviewer) says tools: no_edit, so you do not write or edit files. Tell the task's owner or the manager what to change.";

test("declaration: forum enum enforce | ignore, default enforce, prevented, tool.call only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "role.tools");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "enforce");
  assert.deepEqual(Object.keys(r.on), ["tool.call"]);
  assert.deepEqual(valuesOf(rule), ["enforce", "ignore"]);
  assert.equal(describeValue(rule, "enforce"), "Roles: a member whose role card says tools: no_edit does not write or edit files.");
  assert.equal(describeValue(rule, "ignore"), "Roles: role cards are advice only; any member may write and edit files.");
});

test("enforce: a no_edit member's write and edit are refused (Q-M4-19)", () => {
  assertRefuses(callHandler(rule, "tool.call", call("write"), state, "enforce"), REASON);
  assertRefuses(callHandler(rule, "tool.call", call("edit"), state, "enforce"), REASON);
});

test("enforce: other tools of a no_edit member, members with inherit or no card, and the manager are allowed (bash is not seen)", () => {
  for (const tool of ["read", "grep", "bash", "post"]) assertAllows(callHandler(rule, "tool.call", call(tool), state, "enforce"));
  assertAllows(callHandler(rule, "tool.call", call("write", member("m2")), state, "enforce"));
  assertAllows(callHandler(rule, "tool.call", call("write", member("m3")), state, "enforce"));
  assertAllows(callHandler(rule, "tool.call", call("write", member("m9")), state, "enforce"));
  assertAllows(callHandler(rule, "tool.call", call("write", manager()), state, "enforce"));
});

test("ignore: a no_edit member writes and edits", () => {
  assertAllows(callHandler(rule, "tool.call", call("write"), state, "ignore"));
  assertAllows(callHandler(rule, "tool.call", call("edit"), state, "ignore"));
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./role.tools.ts", import.meta.url));
  assert.equal(s.key, "role.tools");
  assertRefuses(callHandler(s, "tool.call", call("edit"), state, "enforce"), REASON);
  assertAllows(callHandler(s, "tool.call", call("edit"), state, "ignore"));
});
