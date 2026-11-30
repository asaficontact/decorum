// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./thread.tools.ts";

const edit = makeEvent("tool.call", { actor: member("m1"), thread: { id: "T3", type: "review" }, tool: "edit", input: { path: "a.py" }, paths: ["a.py"], mutating: true });

test("inherit: allowed", () => {
  assertAllows(callHandler(rule, "tool.call", edit, makeState(), "inherit"));
});
test("no_edit: refused", () => {
  assertRefuses(callHandler(rule, "tool.call", edit, makeState(), "no_edit"));
});
