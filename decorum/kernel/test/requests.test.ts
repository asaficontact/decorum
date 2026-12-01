// Requests and the defer state machine (M4 stream B, W4.6; Q-M4-4): F-14..F-22. A deferred action opens a request
// and the requester's call returns at once; approve re-raises as the requester (a defer is ignored and not counted,
// a refuse still applies) and performs the action; reject; expiry on the injected scheduler and at trial end; the
// trace order of the fixture trial-decisions; F-17 (manager approver only) is in hooks.test.ts.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import type { HookEvents } from "../src/api.ts";
import { MANAGER } from "../src/constants.ts";
import { inboxOf } from "../src/delivery.ts";
import { actorOf, threadRef } from "../src/hooks.ts";
import { RequestError, requestSentText } from "../src/requests.ts";
import { baseRule, type Fake, fakeRuntime, rule, team , takeFakes, traceProblems } from "./bus-fixtures.ts";

// Every fake trial's trace validates against trace.schema.json and folds to the counters (TR-5, stream D's foldDiffs).
afterEach(() => {
	for (const f of takeFakes()) assert.deepEqual(traceProblems(f), []);
});

const lines = (f: Fake, name: string) => inboxOf(f.rt, name).map((i) => i.line);

function propose(f: Fake, performed: Array<HookEvents["plan.amend"]>, settled: string[] = []) {
	return f.bus.raise(
		"plan.amend",
		{ actor: actorOf("m2"), thread: null, task: null, change: { kind: "add_task", task: { id: "K3", title: "Cover the empty-input case", goal: "g", instructions: "", owner: null, collaborators: [], depends_on: [], files: [], labels: [] } } },
		{
			agent: "m2",
			tool: "propose_task",
			toolCallId: "propose_task_3",
			request: {
				perform: (o) => {
					performed.push(o.event as HookEvents["plan.amend"]);
					f.trace.emit({ kind: "plan_amended", actor: o.event.actor, task: "K3", thread: null, thread_type: null, revision: 2, change: { kind: "add_task", task: "K3" } });
				},
				settled: (state, line) => settled.push(`${state}: ${line}`),
			},
		},
	);
}

function setup(extra: Parameters<typeof fakeRuntime>[0] = [], forum: Record<string, string> = {}) {
	const f = fakeRuntime([baseRule("plan.amend"), ...extra], { "plan.amend": "propose", ...forum });
	team(f, ["m1", "working"], ["m2", "working"]);
	return f;
}

test("F-15/F-19: a deferred action opens R1 and returns at once; approve re-raises as the requester, performs the action, then closes (trace order of trial-decisions)", () => {
	const f = setup();
	const performed: Array<HookEvents["plan.amend"]> = [];
	const o = propose(f, performed);
	assert.equal(o.effect, "defer");
	assert.equal(o.request, "R1");
	assert.equal(requestSentText(o.request!, MANAGER), "Request R1 sent to manager for approval; you will be told the answer.");
	assert.deepEqual(f.trace.kinds(), ["decision", "request_opened"]);
	const [decision] = f.trace.of("decision");
	assert.deepEqual([decision!.effect, decision!.request, decision!.tool, decision!.tool_call_id, decision!.also_refused], ["defer", "R1", "propose_task", "propose_task_3", []]);
	const [opened] = f.trace.of("request_opened");
	assert.deepEqual({ ...opened, seq: 0, at: "" }, {
		seq: 0, at: "", kind: "request_opened", actor: { name: "m2", role: "member" }, task: null, thread: null, thread_type: null,
		request: "R1", state: "pending", note: null, hook: "plan.amend", requester: "m2", approver: MANAGER, rule: "plan.amend",
		question: decision!.reason,
	});
	assert.deepEqual(lines(f, MANAGER), [`[R1] m2 asks to add task "Cover the empty-input case" (${decision!.reason}). Rule: plan.amend. Answer with decide.`]);
	assert.deepEqual(f.requests.pending().map((r) => [r.id, r.requester, r.rule]), [["R1", "m2", "plan.amend"]]);
	assert.equal(performed.length, 0, "the requester is not blocked and nothing is performed yet");
	assert.equal(f.requests.decide("R1", "approve", MANAGER, "[placeholder note]"), "Approved R1; done.");
	assert.equal(performed.length, 1);
	assert.deepEqual(performed[0]!.actor, { name: "m2", role: "member" }, "the action is performed as the requester");
	assert.deepEqual(performed[0]!.approved, { by: MANAGER, request: "R1" });
	assert.deepEqual(f.trace.kinds(), ["decision", "request_opened", "plan_amended", "request_closed"]);
	const [closed] = f.trace.of("request_closed");
	assert.deepEqual([closed!.actor, closed!.state, closed!.note, closed!.request], [{ name: MANAGER, role: "manager" }, "approved", "[placeholder note]", "R1"]);
	assert.deepEqual(lines(f, "m2"), ["[R1] approved by manager"]);
	assert.deepEqual(f.stats.rules["plan.amend"]!.by_hook["plan.amend"], { evaluations: 2, allow: 1, refuse: 0, defer: 1, notify: 0, route: 0, errors: 0 });
	assert.deepEqual(f.requests.counts(), { opened: 1, approved: 1, rejected: 0, expired: 0, approved_then_refused: 0 });
	assert.equal(f.requests.decide("R1", "reject", MANAGER, null), "Request R1 is already closed (approved).");
});

test("F-19: on the re-raise a defer is ignored (and not counted) and a refuse still applies: approved_then_refused tells the requester; the manager reads it in decide's result", () => {
	const later = rule("z.later", `{ "plan.amend": (e, s) => e.approved ? refuse("the plan moved on") : defer(s.manager, "also?") }`);
	const f = setup([later], { "z.later": "on" });
	const performed: Array<HookEvents["plan.amend"]> = [];
	const settled: string[] = [];
	const o = propose(f, performed, settled);
	assert.deepEqual([o.rule, o.alsoDeferred], ["plan.amend", ["z.later"]]);
	const out = f.requests.decide("R1", "approve", MANAGER, null);
	assert.equal(out, "Approved R1, but the rules now refuse it (z.later): the plan moved on");
	assert.deepEqual(performed, []);
	assert.deepEqual(settled, ["approved_then_refused: [R1] approved, then refused: the plan moved on"]);
	assert.deepEqual(lines(f, "m2"), ["[R1] approved, then refused: the plan moved on"]);
	const decisions = f.trace.of("decision");
	assert.deepEqual(decisions.map((d) => [d.effect, d.rule, d.request]), [["defer", "plan.amend", "R1"], ["refuse", "z.later", "R1"]]);
	assert.deepEqual(f.trace.of("request_closed").map((e) => e.state), ["approved_then_refused"]);
	assert.deepEqual(f.stats.rules["z.later"]!.by_hook["plan.amend"], { evaluations: 2, allow: 0, refuse: 1, defer: 1, notify: 0, route: 0, errors: 0 });
	assert.equal(f.requests.counts().approved_then_refused, 1);
});

test("F-20: reject closes the request and tells the requester with the note; only the approver decides; an unknown request is an error", () => {
	const f = setup();
	const settled: string[] = [];
	propose(f, [], settled);
	assert.throws(() => f.requests.decide("R1", "approve", "m1", null), RequestError);
	assert.throws(() => f.requests.decide("R9", "approve", MANAGER, null), /No request R9\. Pending: R1\./);
	assert.equal(f.requests.decide("R1", "reject", MANAGER, "not now"), "Rejected R1.");
	assert.deepEqual(settled, ["rejected: [R1] rejected: not now"]);
	assert.deepEqual(lines(f, "m2"), ["[R1] rejected: not now"]);
	assert.deepEqual(f.requests.pending(), []);
});

test("F-21: a request expires at request.timeout_sec on the scheduler (both parties told); the rest expire at trial end", async () => {
	const f = setup();
	f.set({ "request.timeout_sec": 120 });
	const settled: string[] = [];
	propose(f, [], settled);
	await f.scheduler.advance(119_000);
	assert.equal(f.requests.pending().length, 1);
	await f.scheduler.advance(1_000);
	assert.deepEqual(f.requests.pending(), []);
	assert.deepEqual(settled, ["expired: [R1] expired"]);
	assert.deepEqual(lines(f, "m2"), ["[R1] expired"]);
	assert.equal(lines(f, MANAGER).at(-1), "[R1] expired");
	assert.deepEqual(f.trace.of("request_closed").map((e) => [e.state, e.actor]), [["expired", { name: "kernel", role: "kernel" }]]);
	propose(f, []);
	propose(f, []);
	assert.equal(f.scheduler.pending, 2);
	const gone = f.requests.expire(new Date(f.scheduler.now()).toISOString(), true);
	assert.deepEqual(gone.map((r) => r.id), ["R2", "R3"]);
	assert.equal(f.scheduler.pending, 0, "their timers are cleared");
	assert.deepEqual(f.requests.counts(), { opened: 3, approved: 0, rejected: 0, expired: 3, approved_then_refused: 0 });
});

test("F-22 hand-off: a deferred task.close's settled handler runs on every outcome but approval (the tool returns the task to in_progress)", () => {
	const close = rule("c.close", `{ "task.close": (e, s) => e.approved ? undefined : defer(s.manager, "close " + e.task + "?") }`);
	const f = fakeRuntime([close], { "c.close": "on" });
	team(f, ["m1", "working"]);
	f.forum.add({ id: "T2", type: "work", participants: [MANAGER, "m1"] });
	const task = f.plan.add({ id: "K1", owner: "m1", thread: "T2", state: "in_progress" });
	const raise = () => {
		const o = f.bus.raise("task.close", { actor: actorOf("m1"), thread: threadRef("T2", "work"), task: "K1", summary: "s", evidence: null, owner: "m1" }, {
			agent: "m1",
			tool: "close_task",
			request: { perform: () => void (task.state = "closed"), settled: () => void (task.state = "in_progress") },
		});
		if (o.effect === "defer") task.state = "close_pending";
		return o;
	};
	raise();
	assert.equal(task.state, "close_pending");
	f.requests.decide("R1", "reject", MANAGER, null);
	assert.equal(task.state, "in_progress");
	raise();
	f.requests.decide("R2", "approve", MANAGER, null);
	assert.equal(task.state, "closed");
	assert.deepEqual(f.trace.of("decision").map((d) => [d.thread_type, d.task]), [["work", "K1"], ["work", "K1"]]);
});
