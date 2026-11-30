// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, manager, member } from "../../../kernel/src/testing.ts";
import rule from "./manager.edits.ts";

const write = (actor = manager()) => makeEvent("tool.call", { actor, tool: "write", input: { path: "a.py" }, paths: ["a.py"], mutating: true });

test("false: the manager's write is refused", () => {
  assertRefuses(callHandler(rule, "tool.call", write(), makeState(), false), /Assign the change to a member/);
});
test("false: a member's write is allowed", () => {
  assertAllows(callHandler(rule, "tool.call", write(member("m1")), makeState(), false));
});
test("true: the manager's write is allowed", () => {
  assertAllows(callHandler(rule, "tool.call", write(), makeState(), true));
});
