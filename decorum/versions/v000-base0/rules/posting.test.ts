// Rule test (v000-base0, W1.6, Q-M1-6): every value of `posting`, natively (callHandler on the imported factory)
// and once through the rule sandbox (loadRuleFile). The Q-M1-6 mapping of the deleted enforce.ts assertions is in
// the header of authority.test.ts (row 13 is this file's).
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Actor } from "../../../kernel/src/api.ts";
import { assertAllows, assertNoErrors, assertRefuses, callHandler, describeValue, loadRuleFile, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./posting.ts";

const REASON = "Under this rulebook you may post only in threads you participate in.";
const authority: Actor = { name: "authority", role: "manager" };
// Today's rules.test.ts row 13: w2 posts in a thread with participants [authority, w1].
const state = makeState({ threads: [{ id: "T1", owner: "authority", participants: ["authority", "w1"] }] });
const post = (actor: Actor) => makeEvent("thread.post", { actor, thread: { id: "T1", type: "legacy" }, text: "hello", mentions: [], kind: "note" });

test("all: a non-participant posts", () => {
  assertAllows(callHandler(rule, "thread.post", post(member("w2")), state, "all"));
});
test("participants: a non-participant is refused", () => {
  const outcome = callHandler(rule, "thread.post", post(member("w2")), state, "participants");
  assertRefuses(outcome, REASON);
  assertNoErrors(outcome);
});
test("participants: a participant and the authority post", () => {
  assertAllows(callHandler(rule, "thread.post", post(member("w1")), state, "participants"));
  assertAllows(callHandler(rule, "thread.post", post(authority), state, "participants"));
});
test("describe: today's describeRules sentences", () => {
  assert.equal(describeValue(rule, "all"), "Posting: you may post in any thread.");
  assert.equal(describeValue(rule, "participants"), "Posting: you may post only in threads you participate in.");
});
test("sandbox: the file loads through loadRuleFile and refuses the same way", () => {
  const loaded = loadRuleFile(new URL("./posting.ts", import.meta.url));
  assert.equal(loaded.key, "posting");
  assert.equal(loaded.default, "all");
  assertRefuses(callHandler(loaded, "thread.post", post(member("w2")), state, "participants"), REASON);
  assertAllows(callHandler(loaded, "thread.post", post(member("w1")), state, "participants"));
});
