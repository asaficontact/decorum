// Rule test (v000-base0, W1.6, Q-M1-6): every value of `budget.min_workers_total`, natively (callHandler on the
// imported factory) and once through the rule sandbox (loadRuleFile). The Q-M1-6 mapping of the deleted enforce.ts
// assertions is in the header of authority.test.ts (row 17 is this file's).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Actor, MemberState } from "../../../kernel/src/api.ts";
import { assertAllows, assertNoErrors, assertRefuses, callHandler, describeValue, loadRuleFile, makeEvent, makeState } from "../../../kernel/src/testing.ts";
import rule from "./budget.min_workers_total.ts";

const authority: Actor = { name: "authority", role: "manager" };
const team = (...states: MemberState[]) => makeState({ members: states.map((state, i) => ({ name: `w${i + 1}`, state })) });
const end = makeEvent("trial.end", { actor: authority, open_tasks: [] });
const reason = (min: number, started: number) =>
  `Under this rulebook the task is done by a team of at least ${min} workers, and you have started ${started}. Design the team, open threads, assign the workers, and finish only when their work is verified.`;

test("3: refused with fewer started, with today's reason", () => {
  const outcome = callHandler(rule, "trial.end", end, makeState(), 3);
  assertRefuses(outcome, reason(3, 0));
  assertNoErrors(outcome);
  assertRefuses(callHandler(rule, "trial.end", end, team("idle", "stopped"), 3), reason(3, 2));
});
test("3 (default): allowed with three or more started, whatever their state", () => {
  assertAllows(callHandler(rule, "trial.end", end, team("idle", "stopped", "unspawned"), 3));
  assertAllows(callHandler(rule, "trial.end", end, team("idle", "idle", "idle", "idle"), 3));
});
test("1: refused with none started, allowed with one", () => {
  assertRefuses(callHandler(rule, "trial.end", end, makeState(), 1), reason(1, 0));
  assertAllows(callHandler(rule, "trial.end", end, team("idle"), 1));
});
test("0: allowed with none started", () => {
  assertAllows(callHandler(rule, "trial.end", end, makeState(), 0));
});
test("describe: one sentence per value", () => {
  assert.equal(describeValue(rule, 3), "Budget: at least 3 workers in the trial.");
  assert.equal(describeValue(rule, 0), "Budget: the authority may finish with any number of workers started.");
});
test("sandbox: the file loads through loadRuleFile and refuses the same way", () => {
  const loaded = loadRuleFile(new URL("./budget.min_workers_total.ts", import.meta.url));
  assert.equal(loaded.key, "budget.min_workers_total");
  assert.equal(loaded.default, 3);
  assertRefuses(callHandler(loaded, "trial.end", end, team("idle", "idle"), 3), reason(3, 2));
  assertAllows(callHandler(loaded, "trial.end", end, team("idle", "idle"), 2));
});
