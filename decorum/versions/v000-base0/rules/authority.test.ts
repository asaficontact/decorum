// Rule test (v000-base0, W1.6, Q-M1-6): every value of `authority`, natively (callHandler on the imported factory)
// and once through the rule sandbox (loadRuleFile).
//
// Q-M1-6 mapping. This header is the single place that maps every assertion of the deleted enforce.ts unit tests
// (base_forum/runtime/test/rules.test.ts at tag phase1-m0, and the one other enforce.ts caller among the tests) to
// the test that now makes it. The other v000-base0 rule tests point here.
//
// | #  | Today: test > assertion                                                                  | Now                                                                                   |
// |----|------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------|
// | 1  | rules.test.ts "null budget values mean no cap" > checkBudget(null caps, $1e6, 1e12 ms) ok | Not a rule. checkBudget moves to kernel limits.ts (W1.7); the test stays in the kernel's rules.test.ts with its import changed |
// | 2  | "budget: dollars and wall clock stop the trial" > $10 of $10: not ok                     | Not a rule: as row 1                                                                  |
// | 3  |   ... > rule "budget.usd_per_trial"                                                      | Not a rule: as row 1                                                                  |
// | 4  |   ... > terminate true                                                                   | Not a rule: as row 1                                                                  |
// | 5  |   ... > 9000 s of 9000 s: rule "budget.wall_clock_sec"                                   | Not a rule: as row 1                                                                  |
// | 6  |   ... > $9.99 of $10: ok                                                                 | Not a rule: as row 1                                                                  |
// | 7  | "budget: live and total worker caps" > checkSpawn(live 2/total 3; 1 live, 1 total; +1) ok | budget.max_live_workers.test.ts "2: one more beside one working is allowed" and budget.max_workers_total.test.ts "3: one more beside one started is allowed" |
// | 8  |   ... > checkSpawn(same; +2) refused by "budget.max_live_workers"                        | budget.max_live_workers.test.ts "2: two more beside one working is refused" (the total cap allows that batch: budget.max_workers_total.test.ts "3: two more beside one started is allowed"; live before total is rule-key dispatch order, Q-M1-3) |
// | 9  |   ... > checkSpawn(0 live, 3 total; +1) refused by "budget.max_workers_total"            | budget.max_workers_total.test.ts "3: one more after three started is refused" (the live cap allows it: budget.max_live_workers.test.ts "2: one more with none working is allowed") |
// | 10 | "visibility, posting and closing follow their values" > checkRead(all, w1, [authority]) ok | visibility.test.ts "all: a non-participant reads"                                    |
// | 11 |   ... > checkRead(participants, w1, [authority]) not ok                                  | visibility.test.ts "participants: a non-participant is refused"                       |
// | 12 |   ... > checkRead(participants, w1, [authority, w1]) ok                                  | visibility.test.ts "participants: a participant and the authority read"               |
// | 13 |   ... > checkPost(participants, w2, [authority, w1]) not ok                              | posting.test.ts "participants: a non-participant is refused"                          |
// | 14 |   ... > checkFinish(self, undefined) ok                                                  | closing.test.ts "self: a finish without evidence is allowed"                          |
// | 15 |   ... > checkFinish(evidence, "ok") not ok                                               | closing.test.ts "evidence: a finish with short evidence is refused"                   |
// | 16 |   ... > checkFinish(evidence, "pytest -q tests/test_x.py: 12 passed in 0.4s") ok         | closing.test.ts "evidence: a finish with a line of evidence is allowed"               |
// | 17 | test/prompt-corpus/corpus.ts minTeamReprompt > checkFinishTrial(rb, started) refuses and gives its reason | budget.min_workers_total.test.ts "3: refused with fewer started, with today's reason" (corpus.ts itself gets the reason from budget.min_workers_total.ts through testing.ts, M1 risk 1) |
// | 18 | runtime.test.ts behaviour tests of the rules (max_live_workers, visibility, closing, authority, max_workers_total, min_workers_total refusals) | Unchanged: they drive the runtime, not enforce.ts; they become the paired behaviour tests of the Q-M1-8 mutation test |
//
// checkAuthorityTool had no direct unit test; this file's tests are new.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Actor } from "../../../kernel/src/api.ts";
import { assertAllows, assertNoErrors, assertRefuses, callHandler, describeValue, loadRuleFile, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./authority.ts";

const REASON =
  "Under this rulebook the authority manages and does not change files itself. Assign the change to a worker (assign_workers, or post the change to an existing worker's thread).";
const authority: Actor = { name: "authority", role: "manager" };
const call = (tool: string, actor: Actor = authority) =>
  makeEvent("tool.call", { actor, tool, input: { path: "a.py" }, paths: tool === "bash" ? [] : ["a.py"], mutating: tool === "write" || tool === "edit" });

test("manager: the authority's write and edit are refused, with today's reason", () => {
  for (const tool of ["write", "edit"]) {
    const outcome = callHandler(rule, "tool.call", call(tool), makeState(), "manager");
    assertRefuses(outcome, REASON);
    assertNoErrors(outcome);
  }
});
test("manager: the authority's other tools are allowed (bash is not seen)", () => {
  for (const tool of ["read", "bash", "grep", "find", "ls", "post", "assign_workers"])
    assertAllows(callHandler(rule, "tool.call", call(tool), makeState(), "manager"));
});
test("manager: a worker's write and edit are allowed", () => {
  for (const tool of ["write", "edit"]) assertAllows(callHandler(rule, "tool.call", call(tool, member("w1")), makeState(), "manager"));
});
test("player: the authority's write and edit are allowed", () => {
  for (const tool of ["write", "edit"]) assertAllows(callHandler(rule, "tool.call", call(tool), makeState(), "player"));
});
test("describe: today's describeRules sentences", () => {
  assert.equal(describeValue(rule, "manager"), "Authority: the authority manages; it may not write or edit files, and workers make every change.");
  assert.equal(describeValue(rule, "player"), "Authority: the authority may also write and edit files itself.");
});
test("sandbox: the file loads through loadRuleFile and refuses the same way", () => {
  const loaded = loadRuleFile(new URL("./authority.ts", import.meta.url));
  assert.equal(loaded.key, "authority");
  assert.equal(loaded.default, "manager");
  assertRefuses(callHandler(loaded, "tool.call", call("write"), makeState(), "manager"), REASON);
  assertAllows(callHandler(loaded, "tool.call", call("write"), makeState(), "player"));
});
