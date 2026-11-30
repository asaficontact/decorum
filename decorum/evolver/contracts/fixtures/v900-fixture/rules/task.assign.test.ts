// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./task.assign.ts";

const claim = makeEvent("task.assign", { actor: member("m1"), task: "K2", assignee: "m1", previous_owner: null, claim: true });
const state = makeState({ plan: { submitted: true, revision: 1, tasks: [{ id: "K2", state: "pending", owner: null }] } });

test("manager: a claim is refused", () => {
  assertRefuses(callHandler(rule, "task.assign", claim, state, "manager"));
});
test("self_claim: a claim of an unowned pending task is allowed", () => {
  assertAllows(callHandler(rule, "task.assign", claim, state, "self_claim"));
});
