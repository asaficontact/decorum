// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertDefers, assertRefuses, callHandler, makeEvent, makeState, manager, member } from "../../../kernel/src/testing.ts";
import rule from "./task.close.ts";

const close = (actor = member("m1"), evidence: string | null = null) =>
  makeEvent("task.close", { actor, task: "K1", owner: "m1", summary: "Done.", evidence });

test("every value: a member that does not own the task is refused", () => {
  for (const value of ["self", "evidence", "manager"])
    assertRefuses(callHandler(rule, "task.close", close(member("m2")), makeState(), value), /owner/);
});
test("self: the owner closes", () => {
  assertAllows(callHandler(rule, "task.close", close(), makeState(), "self"));
});
test("evidence: refused without evidence, allowed with it", () => {
  assertRefuses(callHandler(rule, "task.close", close(), makeState(), "evidence"));
  assertAllows(callHandler(rule, "task.close", close(member("m1"), "pytest -q: 12 passed in 0.4s"), makeState(), "evidence"));
});
test("manager: the owner's close is deferred to the manager; the manager closes", () => {
  assertDefers(callHandler(rule, "task.close", close(), makeState(), "manager"), "manager");
  assertAllows(callHandler(rule, "task.close", close(manager()), makeState(), "manager"));
});
