// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, kernel, makeEvent, makeState } from "../../../kernel/src/testing.ts";
import rule from "./task.start.ts";

const start = makeEvent("task.start", { actor: kernel(), task: "K3", member: "m1", open_dependencies: ["K1"] });

test("any: starts with an open dependency", () => {
  assertAllows(callHandler(rule, "task.start", start, makeState(), "any"));
});
test("deps_done: refused while K1 is open", () => {
  assertRefuses(callHandler(rule, "task.start", start, makeState(), "deps_done"), /K1/);
});
