// plan.ts (W4.10): structural validation (P-4, Q-M4-10 structural part), ids and default names (P-2, P-3),
// one-task plans (P-5), the transition table (P-6, Q-M4-11 data part), P-7 queues, open dependencies (H-6).

import assert from "node:assert/strict";
import test from "node:test";
import type { PlanSubmission } from "../src/api.ts";
import type { RawPlan } from "../src/plan.ts";
import { canTransition, findCycle, PlanError, PlanStore, TRANSITIONS } from "../src/plan.ts";

const NOW = "2026-12-02T12:00:00.000Z";
const CTX = { threadTypes: ["general", "work"], roleCards: ["implementer", "tester"] };

function raw(over: Partial<RawPlan> = {}): RawPlan {
	return {
		tasks: [
			{ title: "A", goal: "a", owner: "m1", files: ["src/a.ts"] },
			{ title: "B", goal: "b", owner: "m2" },
			{ title: "C", goal: "c", owner: "m3", depends_on: ["K1"] },
		],
		team: [{ name: "m1", role_card: "implementer" }, { name: "m2" }, { name: "m3", role_card: "tester" }],
		threads: [{ type: "work", title: "A work", goal: "a", tasks: ["K1"] }],
		...over,
	};
}

function checked(p: PlanStore, r: RawPlan): string | null {
	return p.check(p.normalize(r), CTX);
}

test("Q-M4-10 normalize: ids K1..Kn in list order, default names m1, m2 for unnamed entries, nulls for card and persona", () => {
	const p = new PlanStore();
	const plan = p.normalize({ tasks: [{ title: "x", goal: "" }, { title: "y", goal: "" }], team: [{}, { name: "m1" }, { persona: "terse" }] });
	assert.deepEqual(plan.tasks.map((t) => t.id), ["K1", "K2"]);
	assert.deepEqual(plan.team, [
		{ name: "m2", role_card: null, persona: null },
		{ name: "m1", role_card: null, persona: null },
		{ name: "m3", role_card: null, persona: "terse" },
	]);
	assert.deepEqual(plan.threads, []);
});

test("Q-M4-10 structural errors: each names the problem", () => {
	const cases: Array<[string, RawPlan, RegExp]> = [
		["duplicate member", raw({ team: [{ name: "m1" }, { name: "m1" }, { name: "m2" }, { name: "m3" }] }), /"m1" is used twice/],
		["unknown dependency", raw({ tasks: [{ title: "A", goal: "", depends_on: ["K9"] }] }), /depends on K9, which does not exist/],
		["self dependency", raw({ tasks: [{ title: "A", goal: "", depends_on: ["K1"] }] }), /depends on itself/],
		["cycle", raw({ tasks: [{ title: "A", goal: "", depends_on: ["K2"] }, { title: "B", goal: "", depends_on: ["K1"] }] }), /cycle: K1 -> K2 -> K1/],
		["owner not in team", raw({ tasks: [{ title: "A", goal: "", owner: "zed" }] }), /owner "zed" is not in the team/],
		["collaborator not in team", raw({ tasks: [{ title: "A", goal: "", collaborators: ["zed"] }] }), /collaborator "zed" is not in the team/],
		["invalid member name", raw({ team: [{ name: "Bad Name" }] }), /not a valid member name/],
		["reserved member name", raw({ team: [{ name: "manager" }] }), /reserved/],
		["reserved all", raw({ team: [{ name: "all" }] }), /reserved/],
		["unknown thread type", raw({ threads: [{ type: "debate", title: "x", goal: "", tasks: [] }] }), /no thread type "debate"/],
		["absolute files entry", raw({ tasks: [{ title: "A", goal: "", files: ["/etc/passwd"] }] }), /absolute/],
		["files escaping the repo", raw({ tasks: [{ title: "A", goal: "", files: ["src/../../x"] }] }), /leaves the repository/],
		["unknown role card", raw({ team: [{ name: "m1", role_card: "wizard" }] }), /role card "wizard" does not exist/],
		["no tasks", raw({ tasks: [] }), /at least one task/],
		["thread names an unknown task", raw({ threads: [{ type: "work", title: "x", goal: "", tasks: ["K7"] }] }), /names task K7/],
		["task in two threads", raw({ threads: [{ type: "work", title: "x", goal: "", tasks: ["K1"] }, { type: "work", title: "y", goal: "", tasks: ["K1"] }] }), /two threads/],
	];
	for (const [name, r, re] of cases) {
		const p = new PlanStore();
		assert.match(checked(p, r) ?? "(no problem)", re, name);
	}
});

test("Q-M4-10 a second plan is an error pointing to amend_plan; P-5 a one-task one-member plan is valid", () => {
	const p = new PlanStore();
	const one = p.normalize({ tasks: [{ title: "only", goal: "g", owner: "m1" }], team: [{ name: "m1" }] });
	assert.equal(p.check(one, CTX), null);
	p.submit(one, "manager", NOW);
	assert.equal(p.revision, 1);
	assert.equal(p.submitted, true);
	assert.match(p.check(one, CTX)!, /amend_plan/);
	assert.throws(() => p.submit(one, "manager", NOW), PlanError);
});

test("submit links threads, keeps the team, and traces the plan ($defs.plan)", () => {
	const p = new PlanStore();
	const plan: PlanSubmission = p.normalize(raw());
	assert.equal(p.check(plan, CTX), null);
	p.submit(plan, "manager", NOW, { threadIds: ["T2"], callId: "call-1" });
	assert.equal(p.task("K1").thread, "T2");
	assert.equal(p.task("k2").thread, null, "ids are case-insensitive");
	assert.equal(p.task("K1").assigned_by_call, "call-1");
	const tp = p.tracePlan();
	assert.equal(tp.revision, 1);
	assert.deepEqual(tp.team.map((m) => m.name), ["m1", "m2", "m3"]);
	assert.deepEqual(tp.tasks.map((t) => [t.id, t.owner, t.state]), [["K1", "m1", "pending"], ["K2", "m2", "pending"], ["K3", "m3", "pending"]]);
	assert.deepEqual(p.view().tasks.K3!.depends_on, ["K1"]);
	assert.throws(() => p.task("K9"), /No task "K9". Tasks: K1, K2, K3/);
});

test("Q-M4-11 the P-6 transition table: allowed transitions pass, every other one is a tool error", () => {
	const allowed = new Set(Object.entries(TRANSITIONS).flatMap(([from, tos]) => tos.map((to) => `${from}->${to}`)));
	const expected = [
		"pending->in_progress",
		"pending->pending",
		"pending->cancelled",
		"in_progress->closed",
		"in_progress->close_pending",
		"in_progress->stalled",
		"in_progress->pending",
		"in_progress->cancelled",
		"close_pending->closed",
		"close_pending->in_progress",
		"closed->pending",
		"stalled->pending",
		"stalled->closed",
		"stalled->cancelled",
	];
	assert.deepEqual([...allowed].sort(), [...expected].sort());
	const states = ["pending", "in_progress", "close_pending", "closed", "cancelled", "stalled"] as const;
	for (const from of states)
		for (const to of states) {
			const p = new PlanStore();
			p.submit(p.normalize({ tasks: [{ title: "t", goal: "" }], team: [] }), "manager", NOW);
			p.task("K1").state = from;
			if (canTransition(from, to)) assert.equal(p.setState("K1", to, NOW).state, to);
			else assert.throws(() => p.setState("K1", to, NOW), PlanError, `${from}->${to}`);
		}
});

test("setState stamps started_at once, closed_at on close/cancel, and the close fields", () => {
	const p = new PlanStore();
	p.submit(p.normalize({ tasks: [{ title: "t", goal: "", owner: "m1" }], team: [{ name: "m1" }] }), "manager", NOW);
	p.setState("K1", "in_progress", NOW);
	assert.equal(p.currentTaskOf("m1")?.id, "K1");
	p.setState("K1", "close_pending", "2026-12-02T12:01:00.000Z");
	assert.equal(p.currentTaskOf("m1")?.id, "K1", "close_pending counts as the member's task in progress (P-7)");
	p.setState("K1", "closed", "2026-12-02T12:02:00.000Z", { closed_by: "m1", summary: "done", evidence: "ok" });
	const t = p.task("K1");
	assert.equal(t.started_at, NOW);
	assert.equal(t.closed_at, "2026-12-02T12:02:00.000Z");
	assert.deepEqual([t.closed_by, t.summary, t.evidence], ["m1", "done", "ok"]);
	assert.equal(p.currentTaskOf("m1"), null);
});

test("H-6 open dependencies: a cancelled dependency is satisfied, a stalled one is open", () => {
	const p = new PlanStore();
	p.submit(p.normalize({ tasks: [{ title: "a", goal: "" }, { title: "b", goal: "" }, { title: "c", goal: "", depends_on: ["K1", "K2"] }], team: [] }), "manager", NOW);
	assert.deepEqual(p.openDependencies("K3"), ["K1", "K2"]);
	p.setState("K1", "cancelled", NOW);
	p.setState("K2", "in_progress", NOW);
	p.setState("K2", "stalled", NOW);
	assert.deepEqual(p.openDependencies("K3"), ["K2"]);
	p.setState("K2", "closed", NOW);
	assert.deepEqual(p.openDependencies("K3"), []);
	assert.deepEqual(p.dependentsOf("K1").map((t) => t.id), ["K3"]);
});

test("P-7: a member's pending tasks start in assignment order; startCandidates skips busy owners", () => {
	const p = new PlanStore();
	p.submit(p.normalize({ tasks: [{ title: "a", goal: "", owner: "m1" }, { title: "b", goal: "", owner: "m2" }, { title: "c", goal: "" }], team: [{ name: "m1" }, { name: "m2" }] }), "manager", NOW);
	p.setOwner(p.task("K3"), "m1", null);
	assert.deepEqual(p.pendingOf("m1").map((t) => t.id), ["K1", "K3"]);
	assert.deepEqual(p.startCandidates().map((t) => t.id), ["K1", "K2", "K3"]);
	p.setState("K1", "in_progress", NOW);
	assert.deepEqual(p.startCandidates().map((t) => t.id), ["K2"]);
	// reassigning K1 to m1 again puts it at the end of m1's queue
	p.setState("K1", "pending", NOW);
	p.setOwner(p.task("K1"), "m1", null);
	assert.deepEqual(p.pendingOf("m1").map((t) => t.id), ["K3", "K1"]);
});

test("amendments: checkChange per kind, revision +1 per accepted change, reopen counts", () => {
	const p = new PlanStore();
	assert.match(p.checkChange({ kind: "add_member", member: { name: "m9", role_card: null, persona: null } })!, /no plan yet/);
	p.submit(p.normalize({ tasks: [{ title: "a", goal: "", owner: "m1" }], team: [{ name: "m1" }] }), "manager", NOW);
	assert.equal(p.nextTaskId(), "K2");
	p.amend({ kind: "add_task", task: { id: "K2", title: "b", goal: "", instructions: "", owner: null, collaborators: [], depends_on: ["K1"], files: [], labels: [] } }, "m1", NOW);
	assert.equal(p.revision, 2);
	assert.equal(p.task("K2").created_by, "m1");
	assert.match(p.checkChange({ kind: "update_task", task: "K1", fields: { depends_on: ["K2"] } })!, /cycle/);
	p.amend({ kind: "update_task", task: "K2", fields: { title: "bee", files: ["b/**"] } }, "manager", NOW);
	assert.equal(p.task("K2").title, "bee");
	assert.match(p.checkChange({ kind: "reopen_task", task: "K1", reason: "x" })!, /only a closed or stalled task can be reopened/);
	p.setState("K1", "in_progress", NOW);
	p.setState("K1", "closed", NOW, { closed_by: "m1" });
	p.amend({ kind: "reopen_task", task: "K1", reason: "tests fail" }, "manager", NOW);
	assert.equal(p.task("K1").state, "pending");
	assert.equal(p.task("K1").reopened, 1);
	assert.equal(p.task("K1").closed_at, null);
	p.amend({ kind: "cancel_task", task: "K2", reason: "not needed" }, "manager", NOW);
	assert.equal(p.task("K2").state, "cancelled");
	assert.match(p.checkChange({ kind: "cancel_task", task: "K2", reason: "" })!, /cannot be cancelled/);
	assert.match(p.checkChange({ kind: "add_member", member: { name: "m1", role_card: null, persona: null } })!, /already has a member named "m1"/);
	p.amend({ kind: "add_member", member: { name: "m2", role_card: null, persona: null } }, "manager", NOW);
	assert.equal(p.nextMemberName(), "m3");
	assert.equal(p.revision, 6);
	assert.deepEqual(p.openTasks(), ["K1"]);
});

test("findCycle returns a path or null", () => {
	assert.equal(findCycle(new Map([["K1", []], ["K2", ["K1"]]])), null);
	assert.deepEqual(findCycle(new Map([["K1", ["K3"]], ["K2", ["K1"]], ["K3", ["K2"]]])), ["K1", "K3", "K2", "K1"]);
});
