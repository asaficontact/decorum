// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./role.tools.ts";

const state = makeState({ members: [{ name: "m2", role_card: { name: "reviewer", tools: "no_edit", thread_types: ["work"] } }] });
const write = makeEvent("tool.call", { actor: member("m2"), tool: "write", input: { path: "a.py" }, paths: ["a.py"], mutating: true });

test("enforce: a no_edit member's write is refused", () => {
  assertRefuses(callHandler(rule, "tool.call", write, state, "enforce"));
});
test("ignore: allowed", () => {
  assertAllows(callHandler(rule, "tool.call", write, state, "ignore"));
});
