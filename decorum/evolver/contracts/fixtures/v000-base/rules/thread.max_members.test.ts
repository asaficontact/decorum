// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./thread.max_members.ts";

const state = makeState({ threads: [{ id: "T2", type: "work", owner: "manager", participants: ["manager", "m1", "m2"] }] });
const join = makeEvent("thread.join", { actor: member("m3"), thread: { id: "T2", type: "work" }, member: "m3", cause: "self" });

test("2: a third participant besides the owner is refused", () => {
  assertRefuses(callHandler(rule, "thread.join", join, state, 2), /full/);
});
test("3: allowed", () => {
  assertAllows(callHandler(rule, "thread.join", join, state, 3));
});
test("null: no cap", () => {
  assertAllows(callHandler(rule, "thread.join", join, state, null));
});
