// Rule test (v000-base0, W1.6, Q-M1-6): every value of `budget.max_live_workers` on both its hooks, natively
// (callHandler on the imported factory) and once through the rule sandbox (loadRuleFile). The Q-M1-6 mapping of the
// deleted enforce.ts assertions is in the header of authority.test.ts (rows 7 to 9 are partly this file's).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Actor, MemberState } from "../../../kernel/src/api.ts";
import { assertAllows, assertNoErrors, assertRefuses, callHandler, describeValue, kernel, loadRuleFile, makeEvent, makeState } from "../../../kernel/src/testing.ts";
import rule from "./budget.max_live_workers.ts";

const authority: Actor = { name: "authority", role: "manager" };
const team = (...states: MemberState[]) => makeState({ members: states.map((state, i) => ({ name: `w${i + 1}`, state })) });
// One event per assign_workers batch, provisional names, as assignWorkersNow raises it.
const spawn = (count: number) =>
  makeEvent("member.spawn", {
    actor: authority,
    members: Array.from({ length: count }, (_, i) => ({ name: `n${i + 1}`, role_card: null, persona: null })),
    count,
    cause: "assign_workers",
  });
const resume = makeEvent("member.resume", { actor: kernel(), member: "w9", cause: "post" });
const spawnReason = (max: number, live: number, asked: number) =>
  `At most ${max} workers may work at once; ${live} are working and you asked for ${asked} more. Wait for one to finish, or assign fewer.`;
const resumeReason = (max: number, live: number) => `At most ${max} workers may work at once; ${live} are working.`;

test("2: one more beside one working is allowed", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn(1), team("working"), 2));
});
test("2: two more beside one working is refused", () => {
  const outcome = callHandler(rule, "member.spawn", spawn(2), team("working"), 2);
  assertRefuses(outcome, spawnReason(2, 1, 2));
  assertNoErrors(outcome);
});
test("2: one more with none working is allowed", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn(1), team("idle", "idle", "idle"), 2));
});
test("live counts working and waiting; idle, unspawned and stopped do not", () => {
  const mixed = team("working", "waiting", "idle", "unspawned", "stopped");
  assertRefuses(callHandler(rule, "member.spawn", spawn(1), mixed, 2), spawnReason(2, 2, 1));
  assertAllows(callHandler(rule, "member.spawn", spawn(1), mixed, 3));
  assertRefuses(callHandler(rule, "member.resume", resume, mixed, 2), resumeReason(2, 2));
  assertAllows(callHandler(rule, "member.resume", resume, mixed, 3));
});
test("4 (default): four at once are allowed, a fifth is refused", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn(4), makeState(), 4));
  assertAllows(callHandler(rule, "member.spawn", spawn(1), team("working", "working", "working"), 4));
  assertRefuses(callHandler(rule, "member.spawn", spawn(5), makeState(), 4), spawnReason(4, 0, 5));
  assertRefuses(callHandler(rule, "member.spawn", spawn(2), team("working", "working", "working"), 4), spawnReason(4, 3, 2));
});
test("4 (default): resume is allowed below the cap and refused at it, with today's reason", () => {
  assertAllows(callHandler(rule, "member.resume", resume, team("working", "working", "working", "idle"), 4));
  const outcome = callHandler(rule, "member.resume", resume, team("working", "working", "waiting", "working", "idle"), 4);
  assertRefuses(outcome, resumeReason(4, 4));
  assertNoErrors(outcome);
});
test("0: every spawn and resume is refused", () => {
  assertRefuses(callHandler(rule, "member.spawn", spawn(1), makeState(), 0), spawnReason(0, 0, 1));
  assertRefuses(callHandler(rule, "member.resume", resume, team("idle"), 0), resumeReason(0, 0));
});
test("describe: one sentence per value", () => {
  assert.equal(describeValue(rule, 4), "Budget: at most 4 workers at a time.");
  assert.equal(describeValue(rule, 0), "Budget: at most 0 workers at a time.");
});
test("sandbox: the file loads through loadRuleFile and refuses the same way on both hooks", () => {
  const loaded = loadRuleFile(new URL("./budget.max_live_workers.ts", import.meta.url));
  assert.equal(loaded.key, "budget.max_live_workers");
  assert.equal(loaded.default, 4);
  assertRefuses(callHandler(loaded, "member.spawn", spawn(2), team("working"), 2), spawnReason(2, 1, 2));
  assertAllows(callHandler(loaded, "member.spawn", spawn(1), team("working"), 2));
  assertRefuses(callHandler(loaded, "member.resume", resume, team("working", "working"), 2), resumeReason(2, 2));
  assertAllows(callHandler(loaded, "member.resume", resume, team("working", "idle"), 2));
});
