// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, kernel, manager } from "../../../kernel/src/testing.ts";
import rule from "./team.max.ts";

const spawned = makeState({ members: [{ name: "m1", spawned_at: "2026-12-02T12:00:00Z" }, { name: "m2", spawned_at: "2026-12-02T12:00:00Z" }] });
const spawn = makeEvent("member.spawn", { actor: kernel(), members: [{ name: "m3", role_card: "tester", persona: null }], count: 1, cause: "task" });

test("2: a third member is refused", () => {
  assertRefuses(callHandler(rule, "member.spawn", spawn, spawned, 2));
});
test("6: a third member is allowed", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn, spawned, 6));
});
test("null: no cap", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn, spawned, null));
});
test("plan.submit: a plan with a larger team is refused", () => {
  const plan = makeEvent("plan.submit", {
    actor: manager(),
    plan: { tasks: [], threads: [], team: [1, 2, 3].map((i) => ({ name: `m${i}`, role_card: null, persona: null })) },
  });
  assertRefuses(callHandler(rule, "plan.submit", plan, makeState(), 2));
});
test("plan.amend: adding a member past the cap is refused", () => {
  const add = makeEvent("plan.amend", { actor: manager(), change: { kind: "add_member", member: { name: "m3", role_card: null, persona: null } } });
  assertRefuses(callHandler(rule, "plan.amend", add, spawned, 2));
});
