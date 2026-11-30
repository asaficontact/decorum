// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, manager, member } from "../../../kernel/src/testing.ts";
import rule from "./thread.read.ts";

const state = makeState({ threads: [{ id: "T2", type: "work", owner: "manager", participants: ["manager", "m1"] }] });
const read = (actor = member("m2")) => makeEvent("thread.read", { actor, thread: { id: "T2", type: "work" } });

test("all: a non-participant reads", () => {
  assertAllows(callHandler(rule, "thread.read", read(), state, "all"));
});
test("participants: a non-participant is refused; a participant and the manager read", () => {
  assertRefuses(callHandler(rule, "thread.read", read(), state, "participants"));
  assertAllows(callHandler(rule, "thread.read", read(member("m1")), state, "participants"));
  assertAllows(callHandler(rule, "thread.read", read(manager()), state, "participants"));
});
