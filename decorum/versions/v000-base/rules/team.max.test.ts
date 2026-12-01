// BR-3 team.max: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, manager, valuesOf, type StateInit } from "../../../kernel/src/testing.ts";
import type { PlannedTask, TeamEntry } from "../../../kernel/src/api.ts";
import rule from "./team.max.ts";

const entry = (name: string): TeamEntry => ({ name, role_card: null, persona: null });
const team = (started: number, unspawned = 0): StateInit => ({
  members: [
    ...Array.from({ length: started }, (_, i) => ({ name: `m${i + 1}`, state: "idle" as const })),
    ...Array.from({ length: unspawned }, (_, i) => ({ name: `u${i + 1}`, state: "unspawned" as const, spawned_at: null })),
  ],
});
const spawn = (...names: string[]) => makeEvent("member.spawn", { actor: kernel(), members: names.map(entry), count: names.length, cause: "task" });
const submit = (size: number) =>
  makeEvent("plan.submit", { actor: manager(), plan: { tasks: [], team: Array.from({ length: size }, (_, i) => entry(`m${i + 1}`)), threads: [] } });
const addMember = (name: string) => makeEvent("plan.amend", { actor: manager(), change: { kind: "add_member", member: entry(name) } });
const task: PlannedTask = { id: "K9", title: "t", goal: "g", instructions: "", owner: null, collaborators: [], depends_on: [], files: [], labels: [] };

test("declaration: forum int >= 0 or null, default 6, prevented, three hooks, a sentence per value", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "team.max");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, 6);
  assert.deepEqual(r.value, { kind: "int", min: 0, max: null, nullable: true });
  assert.deepEqual(Object.keys(r.on).sort(), ["member.spawn", "plan.amend", "plan.submit"]);
  assert.deepEqual(valuesOf(rule), [0, 6, null]);
  assert.equal(describeValue(rule, 6), "Team size: the team has at most 6 members; a larger plan, team addition or start is refused.");
  assert.equal(describeValue(rule, null), "Team size: the team may have any number of members.");
  assert.match(describeValue(rule, 0), /at most 0 members/);
});

test("member.spawn, 6: a start that would take the started members past 6 is refused, all or nothing", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn("u1"), team(5, 1), 6));
  assertRefuses(callHandler(rule, "member.spawn", spawn("u1"), team(6, 1), 6), /^The team has at most 6 members and 6 have been started\. Give the task to a member who has already been started\.$/);
  assertRefuses(callHandler(rule, "member.spawn", spawn("u1", "u2"), team(5, 2), 6), /and 5 have been started/);
});

test("member.spawn, 0: every start is refused; null: no cap", () => {
  assertRefuses(callHandler(rule, "member.spawn", spawn("u1"), team(0, 1), 0), /at most 0 members and 0 have been started/);
  assertAllows(callHandler(rule, "member.spawn", spawn("u1"), team(40, 1), null));
});

test("plan.submit: a plan whose team is larger than the value is refused", () => {
  assertRefuses(callHandler(rule, "plan.submit", submit(7), {}, 6), "The team has at most 6 members; this plan has 7. Plan for a smaller team.");
  assertAllows(callHandler(rule, "plan.submit", submit(6), {}, 6));
  assertRefuses(callHandler(rule, "plan.submit", submit(1), {}, 0), /at most 0 members; this plan has 1/);
  assertAllows(callHandler(rule, "plan.submit", submit(0), {}, 0));
  assertAllows(callHandler(rule, "plan.submit", submit(30), {}, null));
});

test("plan.amend: a team addition past the value is refused (unspawned entries count); other changes pass", () => {
  assertRefuses(callHandler(rule, "plan.amend", addMember("m9"), team(2, 4), 6), "The team has at most 6 members and already has 6. Give the work to an existing member.");
  assertAllows(callHandler(rule, "plan.amend", addMember("m9"), team(2, 3), 6));
  assertAllows(callHandler(rule, "plan.amend", addMember("m1"), team(6), 6), "an existing name adds no member");
  assertAllows(callHandler(rule, "plan.amend", makeEvent("plan.amend", { actor: manager(), change: { kind: "add_task", task } }), team(6), 6));
  assertRefuses(callHandler(rule, "plan.amend", addMember("m1"), {}, 0), /already has 0/);
  assertAllows(callHandler(rule, "plan.amend", addMember("m9"), team(50), null));
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./team.max.ts", import.meta.url));
  assert.equal(s.key, "team.max");
  assert.equal(s.default, 6);
  assertRefuses(callHandler(s, "plan.submit", submit(4), {}, 3), /at most 3 members; this plan has 4/);
  assertAllows(callHandler(s, "plan.submit", submit(4), {}, null));
});
