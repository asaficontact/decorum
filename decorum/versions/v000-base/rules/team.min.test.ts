// BR-2 team.min: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, loadRule, loadRuleFile, makeEvent, manager, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import rule from "./team.min.ts";

const end = makeEvent("trial.end", { actor: manager(), open_tasks: [] });
const team = (started: number, unspawned = 0): StateInit => ({
  members: [
    ...Array.from({ length: started }, (_, i) => ({ name: `m${i + 1}`, state: i === 0 ? ("stopped" as const) : ("idle" as const) })),
    ...Array.from({ length: unspawned }, (_, i) => ({ name: `u${i + 1}`, state: "unspawned" as const, spawned_at: null })),
  ],
});

test("declaration: forum int >= 0, default 3, prevented, trial.end only, a sentence per value", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "team.min");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, 3);
  assert.deepEqual(r.value, { kind: "int", min: 0, max: null });
  assert.deepEqual(Object.keys(r.on), ["trial.end"]);
  assert.deepEqual(valuesOf(rule), [0, 3]);
  assert.equal(describeValue(rule, 3), "Team size: the trial ends only after at least 3 members have been started.");
  assert.equal(describeValue(rule, 1), "Team size: the trial ends only after at least 1 member has been started.");
  assert.equal(describeValue(rule, 0), "Team size: the trial may end with any number of members started.");
});

test("3: the end is refused while fewer than 3 members have been started; unspawned entries do not count", () => {
  const o = callHandler(rule, "trial.end", end, team(2, 4), 3);
  assertRefuses(o, /^The trial ends only after at least 3 members have been started, and 2 have been\. Plan the work for a team of 3/);
  assertRefuses(callHandler(rule, "trial.end", end, {}, 3), /and 0 have been\./);
});

test("3: the end is allowed once 3 members have been started (a stopped member still counts)", () => {
  assertAllows(callHandler(rule, "trial.end", end, team(3), 3));
  assertAllows(callHandler(rule, "trial.end", end, team(5), 3));
});

test("0: the trial may end with no member started", () => {
  assertAllows(callHandler(rule, "trial.end", end, {}, 0));
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./team.min.ts", import.meta.url));
  assert.equal(s.key, "team.min");
  assert.equal(describeValue(s, 2), "Team size: the trial ends only after at least 2 members have been started.");
  assertRefuses(callHandler(s, "trial.end", end, team(1), 2), /and 1 has been\./);
  assertAllows(callHandler(s, "trial.end", end, team(1), 0));
});
