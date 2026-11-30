// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, manager } from "../../../kernel/src/testing.ts";
import rule from "./trial.end.ts";

const end = makeEvent("trial.end", { actor: manager(), open_tasks: ["K2"] });

test("manager: the manager ends with a task open", () => {
  assertAllows(callHandler(rule, "trial.end", end, makeState(), "manager"));
});
test("all_tasks_closed: refused while K2 is open", () => {
  assertRefuses(callHandler(rule, "trial.end", end, makeState(), "all_tasks_closed"), /K2/);
});
