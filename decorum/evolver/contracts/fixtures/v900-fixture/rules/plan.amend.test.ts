// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertDefers, assertRefuses, callHandler, makeEvent, makeState, manager, member } from "../../../kernel/src/testing.ts";
import rule from "./plan.amend.ts";

const change = { kind: "cancel_task", task: "K2", reason: "Not needed." } as const;
const byMember = makeEvent("plan.amend", { actor: member("m1"), change });
const byManager = makeEvent("plan.amend", { actor: manager(), change });

test("manager: a member's change is refused, the manager's allowed", () => {
  assertRefuses(callHandler(rule, "plan.amend", byMember, makeState(), "manager"));
  assertAllows(callHandler(rule, "plan.amend", byManager, makeState(), "manager"));
});
test("propose: a member's change is deferred to the manager", () => {
  assertDefers(callHandler(rule, "plan.amend", byMember, makeState(), "propose"), "manager");
});
test("any: a member's change is allowed", () => {
  assertAllows(callHandler(rule, "plan.amend", byMember, makeState(), "any"));
});
