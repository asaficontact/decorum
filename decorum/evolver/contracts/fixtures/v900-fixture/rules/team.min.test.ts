// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, manager } from "../../../kernel/src/testing.ts";
import rule from "./team.min.ts";

const end = makeEvent("trial.end", { actor: manager(), open_tasks: [] });
const two = makeState({ members: [{ name: "m1", spawned_at: "2026-12-02T12:00:00Z" }, { name: "m2", spawned_at: "2026-12-02T12:00:00Z" }] });

test("3: refused with two members started", () => {
  assertRefuses(callHandler(rule, "trial.end", end, two, 3));
});
test("2: allowed with two members started", () => {
  assertAllows(callHandler(rule, "trial.end", end, two, 2));
});
test("0: allowed with none started", () => {
  assertAllows(callHandler(rule, "trial.end", end, makeState(), 0));
});
