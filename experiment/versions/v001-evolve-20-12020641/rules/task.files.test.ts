// BR-9 task.files: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, manager, member, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import type { Actor } from "../../../kernel/src/api.ts";
import rule from "./task.files.ts";

const state: StateInit = {
  plan: {
    revision: 1,
    submitted: true,
    tasks: [
      { id: "K1", owner: "m1", state: "in_progress", files: ["src/parser/*.ts", "docs/**/parser.md", "README.md"] },
      { id: "K2", owner: "m2", state: "in_progress", files: ["src/cli/**"] },
      { id: "K3", owner: "m3", state: "in_progress", files: [] },
    ],
  },
  members: [
    { name: "m1", current_task: "K1" },
    { name: "m2", current_task: "K2" },
    { name: "m3", current_task: "K3" },
    { name: "m4", current_task: null, state: "idle" },
  ],
};
const call = (tool: string, paths: string[], actor: Actor = member("m1"), task: string | null = null) =>
  makeEvent("tool.call", { actor, task, tool, input: {}, paths, mutating: tool === "write" || tool === "edit" });

test("declaration: forum enum none | owned, default none, prevented, tool.call only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "task.files");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "none");
  assert.deepEqual(Object.keys(r.on), ["tool.call"]);
  assert.deepEqual(valuesOf(rule), ["none", "owned"]);
  assert.equal(describeValue(rule, "none"), "Files: a member may write and edit any file.");
  assert.equal(describeValue(rule, "owned"), "Files: a member writes and edits only the files its current task lists, when the task lists files.");
});

test("none: a member writes and edits outside its task's files", () => {
  assertAllows(callHandler(rule, "tool.call", call("write", ["src/cli/main.ts"]), state, "none"));
  assertAllows(callHandler(rule, "tool.call", call("edit", ["anything/else.py"]), state, "none"));
});

test("owned: a write or edit outside the current task's globs is refused, naming the owner whose task lists it", () => {
  assertRefuses(
    callHandler(rule, "tool.call", call("write", ["src/cli/main.ts"]), state, "owned"),
    "A member writes and edits only the files its current task lists. src/cli/main.ts is outside K1 (src/parser/*.ts, docs/**/parser.md, README.md). Ask m2, whose task lists it, or the manager.",
  );
  assertRefuses(callHandler(rule, "tool.call", call("edit", ["setup.py"]), state, "owned"), /setup\.py is outside K1 .*Ask the manager to add it to your task\.$/);
  assertRefuses(callHandler(rule, "tool.call", call("edit", ["src/parser/a.ts", "src/parser/deep/b.ts"]), state, "owned"), /src\/parser\/deep\/b\.ts is outside K1/);
});

test("owned: paths inside the globs are allowed (* within a segment, ** across segments, exact names)", () => {
  for (const p of ["src/parser/a.ts", "docs/parser.md", "docs/x/y/parser.md", "README.md"]) assertAllows(callHandler(rule, "tool.call", call("write", [p]), state, "owned"), p);
  assertAllows(callHandler(rule, "tool.call", call("write", ["src/cli/a/b/c.ts"], member("m2")), state, "owned"));
  assertRefuses(callHandler(rule, "tool.call", call("write", ["docs/xparser.md"]), state, "owned"), /docs\/xparser\.md is outside K1/);
});

test("owned: no refusal when the task lists no files, the member has no task, the tool is not write or edit, or the actor is the manager", () => {
  assertAllows(callHandler(rule, "tool.call", call("write", ["src/cli/main.ts"], member("m3")), state, "owned"));
  assertAllows(callHandler(rule, "tool.call", call("write", ["src/cli/main.ts"], member("m4")), state, "owned"));
  for (const tool of ["read", "grep", "ls", "bash"]) assertAllows(callHandler(rule, "tool.call", call(tool, tool === "bash" ? [] : ["src/cli/main.ts"]), state, "owned"));
  assertAllows(callHandler(rule, "tool.call", call("write", ["src/cli/main.ts"], manager()), state, "owned"));
});

test("owned: the event's task is used when the state view gives the member no current task", () => {
  assertRefuses(callHandler(rule, "tool.call", call("write", ["src/cli/main.ts"], member("m4"), "K1"), state, "owned"), /outside K1/);
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./task.files.ts", import.meta.url));
  assert.equal(s.key, "task.files");
  assertRefuses(callHandler(s, "tool.call", call("write", ["src/cli/main.ts"]), state, "owned"), /Ask m2, whose task lists it/);
  assertAllows(callHandler(s, "tool.call", call("write", ["docs/a/parser.md"]), state, "owned"));
  assertAllows(callHandler(s, "tool.call", call("write", ["src/cli/main.ts"]), state, "none"));
});
