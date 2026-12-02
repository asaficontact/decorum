// BR-4 team.max_live: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, valuesOf, type MemberInit, type StateInit } from "../../../kernel/src/testing.ts";
import rule from "./team.max_live.ts";

// `live` members are working or waiting; idle, stopped and unspawned ones are not.
const state = (live: number): StateInit => {
  const members: MemberInit[] = Array.from({ length: live }, (_, i) => ({ name: `m${i + 1}`, state: i % 2 === 0 ? ("working" as const) : ("waiting" as const) }));
  members.push({ name: "idle1", state: "idle" }, { name: "stopped1", state: "stopped" }, { name: "new1", state: "unspawned", spawned_at: null }, { name: "new2", state: "unspawned", spawned_at: null });
  return { members };
};
const spawn = (...names: string[]) =>
  makeEvent("member.spawn", { actor: kernel(), members: names.map((name) => ({ name, role_card: null, persona: null })), count: names.length, cause: "task" });
const resume = makeEvent("member.resume", { actor: kernel(), member: "idle1", cause: "post" });

test("declaration: forum int >= 1, default 4, prevented, member.spawn and member.resume, a sentence per value", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "team.max_live");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, 4);
  assert.deepEqual(r.value, { kind: "int", min: 1, max: null });
  assert.deepEqual(Object.keys(r.on).sort(), ["member.resume", "member.spawn"]);
  assert.deepEqual(valuesOf(rule), [1, 4]);
  assert.equal(describeValue(rule, 4), "Live members: at most 4 members work on tasks at the same time; others wait for a free place.");
  assert.equal(describeValue(rule, 1), "Live members: at most 1 member works on tasks at the same time; others wait for a free place.");
});

test("4, member.spawn: refused when 4 members are live, allowed with 3; a batch is all or nothing", () => {
  assertRefuses(callHandler(rule, "member.spawn", spawn("new1"), state(4), 4), "At most 4 members work at the same time and 4 are working; new1 starts when a place is free.");
  assertAllows(callHandler(rule, "member.spawn", spawn("new1"), state(3), 4));
  assertRefuses(callHandler(rule, "member.spawn", spawn("new1", "new2"), state(3), 4), /and 3 are working; new1, new2 start when/);
});

test("4, member.resume: refused when 4 members are live, allowed with 3; idle, stopped and unspawned do not count", () => {
  assertRefuses(callHandler(rule, "member.resume", resume, state(4), 4), "At most 4 members work at the same time and 4 are working; idle1 is woken when a place is free.");
  assertAllows(callHandler(rule, "member.resume", resume, state(3), 4));
});

test("1: one live member blocks every spawn and resume; none live allows them", () => {
  assertRefuses(callHandler(rule, "member.spawn", spawn("new1"), state(1), 1), /At most 1 member works at the same time and 1 is working/);
  assertRefuses(callHandler(rule, "member.resume", resume, state(1), 1), /and 1 is working; idle1/);
  assertAllows(callHandler(rule, "member.spawn", spawn("new1"), state(0), 1));
  assertAllows(callHandler(rule, "member.resume", resume, state(0), 1));
});

test("member.resume: the member being resumed is not counted against itself", () => {
  const s: StateInit = { members: [{ name: "idle1", state: "working" }] };
  assertAllows(callHandler(rule, "member.resume", resume, s, 1));
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./team.max_live.ts", import.meta.url));
  assert.equal(s.key, "team.max_live");
  assertRefuses(callHandler(s, "member.spawn", spawn("new1"), state(2), 2), /and 2 are working/);
  assertAllows(callHandler(s, "member.spawn", spawn("new1"), state(2), 4));
});
