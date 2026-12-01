// Rule test (v000-base0, W1.6, Q-M1-6): every value of `closing`, natively (callHandler on the imported factory)
// and once through the rule sandbox (loadRuleFile). The Q-M1-6 mapping of the deleted enforce.ts assertions is in
// the header of authority.test.ts (rows 14 to 16 are this file's).
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertNoErrors, assertRefuses, callHandler, describeValue, loadRuleFile, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./closing.ts";

const REASON =
  "Under this rulebook you may finish only with evidence: give the commands you ran to check the work and what they printed (at least a line).";
const finish = (evidence: string | null) =>
  makeEvent("task.close", { actor: member("w1"), thread: { id: "T1", type: "legacy" }, summary: "wrote 3 tests", evidence, owner: "w1" });
const state = makeState();

test("self: a finish without evidence is allowed", () => {
  assertAllows(callHandler(rule, "task.close", finish(null), state, "self"));
  assertAllows(callHandler(rule, "task.close", finish("ok"), state, "self"));
});
test("evidence: a finish with short evidence is refused", () => {
  const outcome = callHandler(rule, "task.close", finish("ok"), state, "evidence");
  assertRefuses(outcome, REASON);
  assertNoErrors(outcome);
});
test("evidence: a finish without evidence is refused", () => {
  assertRefuses(callHandler(rule, "task.close", finish(null), state, "evidence"), REASON);
  assertRefuses(callHandler(rule, "task.close", finish(""), state, "evidence"), REASON);
});
test("evidence: whitespace does not count; 20 characters after trimming is enough", () => {
  assertRefuses(callHandler(rule, "task.close", finish(`   ${"x".repeat(19)}   `), state, "evidence"), REASON);
  assertAllows(callHandler(rule, "task.close", finish(`  ${"x".repeat(20)}\n`), state, "evidence"));
});
test("evidence: a finish with a line of evidence is allowed", () => {
  assertAllows(callHandler(rule, "task.close", finish("pytest -q tests/test_x.py: 12 passed in 0.4s"), state, "evidence"));
});
test("describe: today's describeRules sentences", () => {
  assert.equal(describeValue(rule, "self"), "Closing: a worker finishes its own assignment with a summary.");
  assert.equal(describeValue(rule, "evidence"), "Closing: a worker finishes only with evidence: the commands it ran to check the work and what they printed.");
});
test("sandbox: the file loads through loadRuleFile and refuses the same way", () => {
  const loaded = loadRuleFile(new URL("./closing.ts", import.meta.url));
  assert.equal(loaded.key, "closing");
  assert.equal(loaded.default, "self");
  assertRefuses(callHandler(loaded, "task.close", finish("ok"), state, "evidence"), REASON);
  assertAllows(callHandler(loaded, "task.close", finish("pytest -q tests/test_x.py: 12 passed in 0.4s"), state, "evidence"));
});
