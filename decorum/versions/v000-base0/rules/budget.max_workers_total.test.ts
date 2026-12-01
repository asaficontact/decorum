// Rule test (v000-base0, W1.6, Q-M1-6): every value of `budget.max_workers_total`, natively (callHandler on the
// imported factory) and once through the rule sandbox (loadRuleFile). The Q-M1-6 mapping of the deleted enforce.ts
// assertions is in the header of authority.test.ts (rows 7 to 9 are partly this file's).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Actor, MemberState } from "../../../kernel/src/api.ts";
import { assertAllows, assertNoErrors, assertRefuses, callHandler, describeValue, loadRuleFile, makeEvent, makeState } from "../../../kernel/src/testing.ts";
import rule from "./budget.max_workers_total.ts";

const authority: Actor = { name: "authority", role: "manager" };
const team = (...states: MemberState[]) => makeState({ members: states.map((state, i) => ({ name: `w${i + 1}`, state })) });
const spawn = (count: number) =>
  makeEvent("member.spawn", {
    actor: authority,
    members: Array.from({ length: count }, (_, i) => ({ name: `n${i + 1}`, role_card: null, persona: null })),
    count,
    cause: "assign_workers",
  });
const reason = (max: number, total: number) =>
  `At most ${max} workers may be started in this trial; ${total} have been. Reuse a worker by posting to its thread.`;

test("3: one more beside one started is allowed", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn(1), team("working"), 3));
});
test("3: two more beside one started is allowed", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn(2), team("working"), 3));
});
test("3: one more after three started is refused", () => {
  const outcome = callHandler(rule, "member.spawn", spawn(1), team("idle", "idle", "stopped"), 3);
  assertRefuses(outcome, reason(3, 3));
  assertNoErrors(outcome);
});
test("every member counts toward the total, unspawned included", () => {
  assertRefuses(callHandler(rule, "member.spawn", spawn(1), team("unspawned", "working", "waiting"), 3), reason(3, 3));
  assertRefuses(callHandler(rule, "member.spawn", spawn(3), team("unspawned"), 3), reason(3, 1));
});
test("6 (default): up to six in the trial", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn(6), makeState(), 6));
  assertAllows(callHandler(rule, "member.spawn", spawn(3), team("idle", "idle", "working"), 6));
  assertRefuses(callHandler(rule, "member.spawn", spawn(4), team("idle", "idle", "working"), 6), reason(6, 3));
});
test("0: every spawn is refused", () => {
  assertRefuses(callHandler(rule, "member.spawn", spawn(1), makeState(), 0), reason(0, 0));
});
test("null: no cap", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn(50), team("idle", "idle", "idle", "idle", "idle", "idle"), null));
});
test("describe: one sentence per value", () => {
  assert.equal(describeValue(rule, 6), "Budget: at most 6 workers in the trial.");
  assert.equal(describeValue(rule, null), "Budget: any number of workers may be started in the trial.");
});
test("sandbox: the file loads through loadRuleFile and refuses the same way", () => {
  const loaded = loadRuleFile(new URL("./budget.max_workers_total.ts", import.meta.url));
  assert.equal(loaded.key, "budget.max_workers_total");
  assert.equal(loaded.default, 6);
  assertRefuses(callHandler(loaded, "member.spawn", spawn(1), team("idle", "idle", "idle"), 3), reason(3, 3));
  assertAllows(callHandler(loaded, "member.spawn", spawn(1), team("idle", "idle", "idle"), null));
});
