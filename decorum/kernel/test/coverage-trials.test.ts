// Q-M4-13's real-trial gaps: what no other test of the suite does in a forum trial the coverage collector sees
// (test/coverage-preload.ts observes ForumRuntime.run, not the fake-forum harness). Each trial runs a real
// ForumRuntime on pi's faux provider (testing.ts runScriptedTrial):
//   - the (task.assign, defer) pair applied: a member's claim_task deferred by the fixture rule fx.task_assign
//     (a defer on the manager's own assignment is discarded, F-17, so only a member's claim applies it);
//   - the values `request.timeout_sec 30` and `team.max 0` in force;
//   - an error from each of the manager's tools amend_plan, assign_task, reopen_task, decide and merge_member
//     (`workspace: isolated`, which offers merge_member). `wait` documents no error (coverage-report.ts
//     TOOLS_WITH_ERRORS).

import assert from "node:assert/strict";
import { test } from "node:test";
import type { AgentScript } from "../src/testing.ts";
import { call, runScriptedTrial, say } from "../src/testing.ts";
import { baseVersionDir, managerScript, memberScript, plan, planTask, versionWithFixtures } from "./helpers.ts";

const TRIAL_TIMEOUT_MS = 180_000;

test("Q-M4-13 coverage: a member's claim deferred by fx.task_assign opens a request the manager approves", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const versionDir = versionWithFixtures({ "fx.task_assign": "defer" });
	const manager = managerScript({ plan: plan([planTask("m1"), planTask(null)], ["m1"]), settle: ["K1", "K2"] });
	const m1 = memberScript(() => [{ tool: "claim_task", input: { task: "K2" } }]);
	const t = await runScriptedTrial({ versionDir, set: { "forum.team.min": 0, "forum.task.assign": "self_claim", "forum.request.timeout_sec": 30 }, manager, members: { m1 }, wallClockSec: 120 });
	const deferred = t.decisions({ rule: "fx.task_assign", effect: "defer", hook: "task.assign" });
	assert.ok(deferred.length >= 1, JSON.stringify(t.decisions()));
	assert.ok(deferred.every((d) => d.member === "m1"), "only the member's claim is deferred");
	assert.ok(t.eventsOf("request_opened").length >= 1);
	assert.ok(t.eventsOf("task_assigned").some((e) => e.task === "K2" && e.claim === true && e.assignee === "m1"), "approved, then assigned");
	assert.equal((t.summary.rulebook as { forum: { [k: string]: unknown } }).forum["request.timeout_sec"], 30);
	assert.deepEqual(t.ruleErrors().filter((e) => e.rule === "fx.task_assign" && e.hook === "task.assign" && e.code !== "effect_not_accepted"), []);
});

/** The manager's tool calls that each end in a tool error, then it ends. */
const ERROR_CALLS = [
	call("amend_plan", { add_tasks: [planTask(null)] }),
	call("assign_task", { task: "K9", owner: "m9" }),
	call("reopen_task", { task: "K9", reason: "Not done." }),
	call("decide", { request: "R9", decision: "approve" }),
	call("merge_member", { member: "m9" }),
];

test("Q-M4-13 coverage: the manager's amend_plan, assign_task, reopen_task, decide and merge_member error; team.max 0 in force", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager: AgentScript = (turn) => (turn.step < ERROR_CALLS.length ? ERROR_CALLS[turn.step]! : say("Done."));
	const t = await runScriptedTrial({
		versionDir: baseVersionDir(),
		set: { "forum.team.min": 0, "forum.team.max": 0, "forum.workspace": "isolated" },
		manager,
		members: { "*": memberScript() },
		wallClockSec: 60,
	});
	assert.equal(t.summary.end_reason, "manager_done");
	assert.equal((t.summary.rulebook as { forum: { [k: string]: unknown } }).forum["team.max"], 0);
	// a forum tool's error is logged as a note `<tool>: <message>` (T-3)
	const errored = new Set(t.eventsOf("note").map((e) => /^([a-z_]+): /.exec(String(e.text))?.[1]));
	for (const tool of ["amend_plan", "assign_task", "reopen_task", "decide", "merge_member"]) assert.ok(errored.has(tool), `${tool} errored: ${JSON.stringify([...errored])}`);
});
