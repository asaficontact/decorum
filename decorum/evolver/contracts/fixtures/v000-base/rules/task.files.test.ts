// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./task.files.ts";

const state = makeState({
  plan: { submitted: true, revision: 1, tasks: [{ id: "K1", owner: "m1", state: "in_progress", files: ["src/app/**"] }] },
  members: [{ name: "m1", current_task: "K1" }],
});
const edit = (path: string) => makeEvent("tool.call", { actor: member("m1"), tool: "edit", input: { path }, paths: [path], mutating: true });

test("none: any path", () => {
  assertAllows(callHandler(rule, "tool.call", edit("docs/x.md"), state, "none"));
});
test("owned: inside the task's files allowed, outside refused", () => {
  assertAllows(callHandler(rule, "tool.call", edit("src/app/main.py"), state, "owned"));
  assertRefuses(callHandler(rule, "tool.call", edit("docs/x.md"), state, "owned"), /outside the files of K1/);
});
