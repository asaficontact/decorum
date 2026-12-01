// Rule test (v000-base0, W1.6, Q-M1-6): every value of `visibility`, natively (callHandler on the imported factory)
// and once through the rule sandbox (loadRuleFile). The Q-M1-6 mapping of the deleted enforce.ts assertions is in
// the header of authority.test.ts (rows 10 to 12 are this file's).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Actor } from "../../../kernel/src/api.ts";
import { assertAllows, assertNoErrors, assertRefuses, callHandler, describeValue, loadRuleFile, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./visibility.ts";

const REASON = "Under this rulebook you may read only threads you participate in.";
const authority: Actor = { name: "authority", role: "manager" };
// Today's rules.test.ts: thread participants [authority] (row 11) and [authority, w1] (row 12).
const state = makeState({
  threads: [
    { id: "T1", owner: "authority", participants: ["authority"] },
    { id: "T2", owner: "authority", participants: ["authority", "w1"] },
  ],
});
const read = (thread: string, actor: Actor = member("w1")) => makeEvent("thread.read", { actor, thread: { id: thread, type: "legacy" } });

test("all: a non-participant reads", () => {
  assertAllows(callHandler(rule, "thread.read", read("T1"), state, "all"));
});
test("participants: a non-participant is refused", () => {
  const outcome = callHandler(rule, "thread.read", read("T1"), state, "participants");
  assertRefuses(outcome, REASON);
  assertNoErrors(outcome);
});
test("participants: a participant and the authority read", () => {
  assertAllows(callHandler(rule, "thread.read", read("T2"), state, "participants"));
  assertAllows(callHandler(rule, "thread.read", read("T2", authority), state, "participants"));
  assertAllows(callHandler(rule, "thread.read", read("T1", authority), state, "participants"));
});
test("describe: today's describeRules sentences", () => {
  assert.equal(describeValue(rule, "all"), "Visibility: you may read every thread.");
  assert.equal(describeValue(rule, "participants"), "Visibility: you may read only threads you participate in.");
});
test("sandbox: the file loads through loadRuleFile and refuses the same way", () => {
  const loaded = loadRuleFile(new URL("./visibility.ts", import.meta.url));
  assert.equal(loaded.key, "visibility");
  assert.equal(loaded.default, "all");
  assertRefuses(callHandler(loaded, "thread.read", read("T1"), state, "participants"), REASON);
  assertAllows(callHandler(loaded, "thread.read", read("T2"), state, "participants"));
});
