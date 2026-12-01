// Forum v2 tools (W4.12; 04 section 1): Q-M4-10 (plan validation through submit_plan), Q-M4-11 (task transitions
// with who is told), Q-M4-14 (each tool's success path, documented errors, hooks raised with their fields, fixed
// schemas, no assign_workers or finish), Q-M4-7 (auto-open, auto-join, list_threads, post then join), and the
// deferred-action hand-offs for stream B (Q-M4-4, C's part). Driven on a real ForumRuntime with fake ports
// (test/fake-forum.ts): the hook bus is scripted, so these tests pin the kernel's side of each hook, not a rule.

import assert from "node:assert/strict";
import test from "node:test";
import { MANAGER } from "../src/constants.ts";
import { FORUM_TOOLS } from "../src/prompts.ts";
import { applyApproved, RefusalError } from "../src/tools/actions.ts";
import * as A from "../src/tools/actions.ts";
import { managerTools } from "../src/tools/manager.ts";
import { memberTools } from "../src/tools/member.ts";
import type { ForumRuntime } from "../src/trial.ts";
import type { FakePolicy, Harness, HarnessOptions } from "./fake-forum.ts";
import { addManager, harness, settle } from "./fake-forum.ts";

const PLAN = {
	tasks: [
		{ title: "Write a", goal: "a exists", instructions: "write a.md", owner: "m1", files: ["a.md"] },
		{ title: "Write b", goal: "b exists", instructions: "write b.md", owner: "m2" },
		{ title: "Test a", goal: "a tested", instructions: "test a", owner: "m3", depends_on: ["K1"] },
	],
	team: [{ name: "m1", role_card: "implementer" }, { name: "m2", role_card: "implementer" }, { name: "m3", role_card: "tester" }],
	threads: [
		{ type: "work", title: "a", goal: "a", tasks: ["K1"] },
		{ type: "work", title: "b", goal: "b", tasks: ["K2"] },
		{ type: "work", title: "test a", goal: "t", tasks: ["K3"] },
	],
};

async function setup(opts: HarnessOptions = {}, policy?: FakePolicy): Promise<Harness> {
	const h = await harness(opts);
	if (policy) h.bus.policy = policy;
	addManager(h.rt);
	h.rt.trace.emit((await import("../src/trace.ts")).trialStartedEvent(h.rt));
	(h.rt as unknown as { startForum(): void }).startForum();
	return h;
}

async function withPlan(opts: HarnessOptions = {}, policy?: FakePolicy): Promise<Harness> {
	const h = await setup(opts, policy);
	A.submitPlan(h.rt, MANAGER, PLAN, "call-plan");
	await settle(h.rt);
	return h;
}

function tool(rt: ForumRuntime, agent: string, name: string) {
	const tools = agent === MANAGER ? managerTools(rt, agent) : memberTools(rt, agent);
	const t = tools.find((x) => x.name === name);
	assert.ok(t, `${agent} has no tool ${name}`);
	return (p: unknown) => (t.execute as unknown as (id: string, p: unknown) => Promise<{ content: { text: string }[] }>)(`call-${name}`, p).then((r) => r.content[0]!.text);
}

const refuseOn = (hook: string, rule = hook, reason = "no") => ((h: string) => (h === hook ? { effect: "refuse", rule, reason } : undefined)) as FakePolicy;

// ---------------------------------------------------------------------------------------------------------
// Start-up: auto_open (Q-M4-7), trial.start, trace header
// ---------------------------------------------------------------------------------------------------------

test("Q-M4-7 start: trial_started first, the auto-open type is opened by the kernel and owned by the manager; trial.start raised, no thread.create", async () => {
	const { rt, bus, trace } = await setup();
	assert.deepEqual(trace.kinds(), ["trial_started", "thread_opened"]);
	const started = trace.of("trial_started")[0]!;
	assert.equal(started.seq, 1);
	assert.equal(started.version.name, "v000-base");
	assert.match(started.version.sha256, /^[0-9a-f]{64}$/);
	const opened = trace.of("thread_opened")[0]!;
	assert.equal(opened.thread.type, "general");
	assert.equal(opened.thread.owner, MANAGER);
	assert.deepEqual(opened.actor, { name: "kernel", role: "kernel" });
	assert.deepEqual([...bus.raised], ["trial.start"]);
	assert.equal(rt.forum.thread("T1").title, "general");
});

// ---------------------------------------------------------------------------------------------------------
// submit_plan (Q-M4-10, P-4a)
// ---------------------------------------------------------------------------------------------------------

test("Q-M4-10 submit_plan: real plan.submit, then probes, then the real raises, then creation; trace and start chain order", async () => {
	const h = await setup();
	const out = A.submitPlan(h.rt, MANAGER, PLAN, "call-plan");
	assert.match(out, /Plan accepted \(revision 1\): tasks K1, K2, K3; threads T2, T3, T4; team m1, m2, m3/);
	const seq = h.bus.calls.filter((c) => c.hook !== "trial.start").map((c) => `${c.probe ? "probe " : ""}${c.hook}${c.fields.task ? ` ${c.fields.task}` : ""}`);
	assert.deepEqual(seq.slice(0, 13), [
		"plan.submit",
		"probe thread.create",
		"probe thread.create",
		"probe thread.create",
		"probe task.assign K1",
		"probe task.assign K2",
		"probe task.assign K3",
		"thread.create",
		"thread.create",
		"thread.create",
		"task.assign K1",
		"task.assign K2",
		"task.assign K3",
	]);
	// start chain: task.start (kernel) then member.spawn (count 1, cause task) per owner
	assert.deepEqual(seq.slice(13), ["task.start K1", "member.spawn K1", "task.start K2", "member.spawn K2", "task.start K3", "member.spawn K3"]);
	const spawn = h.bus.real("member.spawn")[0]!.fields;
	assert.equal(spawn.count, 1);
	assert.equal(spawn.cause, "task");
	assert.deepEqual(spawn.actor, { name: "kernel", role: "kernel" });
	const start = h.bus.real("task.start")[2]!.fields;
	assert.deepEqual(start.open_dependencies, ["K1"]);
	assert.deepEqual(start.thread, { id: "T4", type: "work" });
	// task.assign carries the planned thread and no previous owner
	const assign = h.bus.real("task.assign")[0]!.fields;
	assert.deepEqual([assign.assignee, assign.previous_owner, assign.claim], ["m1", null, false]);
	assert.deepEqual(assign.thread, { id: "T2", type: "work" });
	// F-12a: spawned and live before any await
	assert.equal(h.rt.members.get("m1")!.state, "working");
	assert.notEqual(h.rt.members.get("m1")!.spawned_at, null);
	assert.equal(h.rt.plan.task("K1").state, "in_progress");
	await settle(h.rt);
	const kinds = h.trace.kinds().slice(2);
	assert.deepEqual(kinds.slice(0, 7), ["thread_opened", "thread_opened", "thread_opened", "plan_submitted", "task_assigned", "task_assigned", "task_assigned"]);
	// per member: member_spawned -> thread_joined (auto) -> thread_joined (assignment) -> task_started
	const m1 = h.trace.events.filter((e) => ("member" in e && e.member === "m1") || (e.kind === "task_started" && e.member === "m1"));
	assert.deepEqual(m1.map((e) => (e.kind === "thread_joined" ? `${e.kind}:${e.cause}:${e.thread}` : e.kind)), ["member_spawned", "thread_joined:auto:T1", "thread_joined:assignment:T2", "task_started"]);
	const spawned = h.trace.of("member_spawned")[0]!;
	assert.equal(spawned.spawned_by, "call-plan");
	assert.equal(spawned.role_card, "implementer");
	assert.equal(h.trace.of("plan_submitted")[0]!.plan.tasks[0]!.thread, "T2");
	assert.deepEqual(h.rt.forum.thread("T1").participants, [MANAGER, "m1", "m2", "m3"]);
	// the assignment messages went to the members before they were spawned: held, then handed over
	assert.deepEqual(h.deliveries.routed.filter((r) => r.msg.kind === "task_assigned").map((r) => r.to), [["m1"], ["m2"], ["m3"]]);
	assert.equal(h.rt.members.get("m1")!.held?.length ?? 0, 0);
});

test("Q-M4-10 atomicity: one refused assignment creates nothing and lists the refusal (the probe is promoted to a real raise)", async () => {
	const h = await setup({}, (hook, ev) => (hook === "task.assign" && ev.task === "K2" ? { effect: "refuse", rule: "task.assign", reason: "not m2" } : undefined));
	assert.throws(() => A.submitPlan(h.rt, MANAGER, PLAN, "c"), (e: Error) => e instanceof RefusalError && /nothing was created/.test(e.message) && /K2 to m2 refused by task.assign: not m2/.test(e.message));
	assert.equal(h.rt.plan.submitted, false);
	assert.equal(h.rt.forum.threads().length, 1);
	assert.equal(h.rt.members.size, 0);
	assert.equal(h.bus.real("task.assign").length, 1, "the refused probe is raised for real so its decision is logged");
	assert.deepEqual(h.trace.kinds(), ["trial_started", "thread_opened"]);
	// plan.submit refused too: every refusal listed
	h.bus.policy = (hook) => (hook === "plan.submit" || hook === "thread.create" ? { effect: "refuse", rule: hook, reason: "x" } : undefined);
	assert.throws(() => A.submitPlan(h.rt, MANAGER, PLAN, "c"), /plan.submit refused by plan.submit: x[\s\S]*thread "a" \(work\) refused/);
});

test("Q-M4-10 structural errors are tool errors logged as notes; a second submit_plan points to amend_plan", async () => {
	const h = await setup();
	const submit = tool(h.rt, MANAGER, "submit_plan");
	await assert.rejects(submit({ ...PLAN, team: [{ name: "m1" }, { name: "m1" }, { name: "m3" }] }), /"m1" is used twice/);
	await assert.rejects(submit({ ...PLAN, threads: [{ type: "debate", title: "x", goal: "", tasks: [] }] }), /no thread type "debate"/);
	assert.equal(h.bus.real("plan.submit").length, 0, "no hook before the structural check passes");
	const notes = h.trace.of("note");
	assert.equal(notes.length, 2);
	assert.equal(notes[0]!.agent, MANAGER);
	assert.match(notes[0]!.text, /^submit_plan: .*used twice/);
	assert.match(await submit({ tasks: [{ title: "only", goal: "g", owner: "m1" }], team: [{ name: "m1" }] }), /Plan accepted/);
	await assert.rejects(submit(PLAN), /amend_plan/);
	assert.match(h.trace.of("note").at(-1)!.text, /amend_plan/);
});

test("team.spawn: upfront spawns every team entry at plan acceptance (cause upfront)", async () => {
	const h = await setup({ forum: { "team.spawn": "upfront" } });
	A.submitPlan(h.rt, MANAGER, { tasks: [{ title: "a", goal: "", owner: "m1" }], team: [{ name: "m1" }, { name: "m2" }] }, "cp");
	const spawns = h.bus.real("member.spawn").map((c) => [c.fields.cause, (c.fields.members as { name: string }[])[0]!.name]);
	assert.deepEqual(spawns, [["upfront", "m1"], ["upfront", "m2"]]);
	await settle(h.rt);
	assert.equal(h.rt.members.get("m2")!.state, "idle");
	assert.equal(h.rt.members.get("m1")!.current_task, "K1");
	assert.equal(h.trace.of("member_spawned").length, 2);
	assert.equal(h.trace.of("task_started")[0]!.member, "m1");
});

// ---------------------------------------------------------------------------------------------------------
// Shared tools
// ---------------------------------------------------------------------------------------------------------

test("Q-M4-7/H-12 post: thread.post first; a non-participant author's join (cause post) is refused but the post stands; then routing", async () => {
	const h = await withPlan({}, (hook, ev) => (hook === "thread.join" && ev.cause === "post" ? { effect: "refuse", rule: "thread.join", reason: "assigned only" } : undefined));
	h.bus.calls.length = 0;
	const out = A.post(h.rt, "m1", { thread: "T3", text: "hi @m2 and @manager", kind: "question" }, "cp");
	assert.match(out, /^Posted P1 in T3\. You are not a participant of T3: assigned only\.$/);
	assert.deepEqual(h.bus.calls.map((c) => c.hook), ["thread.post", "thread.join"]);
	const ev = h.bus.calls[0]!.fields;
	assert.deepEqual([ev.kind, ev.text, ev.mentions], ["question", "hi @m2 and @manager", ["m2", "manager"]]);
	assert.equal(h.bus.calls[1]!.fields.cause, "post");
	assert.ok(!h.rt.forum.thread("T3").participants.includes("m1"));
	const post = h.trace.of("post")[0]!;
	assert.equal(post.post.kind, "question");
	assert.equal(h.deliveries.routed.at(-1)!.msg.kind, "post");
	// a participant posts without a join
	h.bus.calls.length = 0;
	A.post(h.rt, "m1", { thread: "T2", text: "done" });
	assert.deepEqual(h.bus.calls.map((c) => c.hook), ["thread.post"]);
	// join allowed: the author becomes a participant
	h.bus.policy = () => undefined;
	A.post(h.rt, "m1", { thread: "T3", text: "again" });
	assert.ok(h.rt.forum.thread("T3").participants.includes("m1"));
	assert.equal(h.trace.of("thread_joined").at(-1)!.cause, "post");
});

test("post errors: refused, unknown thread, closed thread, empty text, bad kind", async () => {
	const h = await withPlan({}, refuseOn("thread.post", "thread.post", "participants only"));
	const post = tool(h.rt, "m1", "post");
	await assert.rejects(post({ thread: "T2", text: "x" }), /^Error: Refused by the rulebook \(thread.post\): participants only/);
	assert.equal(h.rt.forum.posts("T2").length, 0);
	assert.equal(h.trace.of("note").length, 0, "a refusal is a decision, not a note");
	h.bus.policy = () => undefined;
	await assert.rejects(post({ thread: "T9", text: "x" }), /No thread "T9"/);
	await assert.rejects(post({ thread: "T2", text: "  " }), /needs text/);
	await assert.rejects(post({ thread: "T2", text: "x", kind: "shout" }), /not a post kind/);
	A.closeThread(h.rt, MANAGER, { thread: "T2", summary: "done" });
	await assert.rejects(post({ thread: "T2", text: "x" }), /T2 is closed/);
	assert.equal(h.trace.of("note").length, 4);
});

test("read_thread, list_threads (F-30), list_tasks", async () => {
	const h = await withPlan();
	A.post(h.rt, "m1", { thread: "T2", text: "progress" });
	const read = A.readThread(h.rt, "m2", { thread: "T2" });
	assert.match(read, /^T2 "a" \(work, open\), owner manager\nParticipants: manager, m1\nTasks: K1\nGoal: a\n\nP1 m1: progress$/);
	assert.equal(h.bus.real("thread.read").at(-1)!.fields.actor && (h.bus.real("thread.read").at(-1)!.fields.actor as { name: string }).name, "m2");
	h.bus.policy = (hook, ev) => (hook === "thread.read" && (ev.thread as { id: string }).id === "T3" ? { effect: "refuse", rule: "thread.read", reason: "no" } : undefined);
	await assert.rejects(tool(h.rt, "m1", "read_thread")({ thread: "T3" }), /Refused by the rulebook \(thread.read\)/);
	const list = A.listThreads(h.rt, "m3");
	assert.match(list, /^T1 "general" \(general, open\) owner manager; participants manager, m1, m2, m3; 0 posts, 0 not sent to you$/m);
	assert.match(list, /^T2 "a" \(work, open\) .* 1 posts, 1 not sent to you$/m);
	assert.match(list, /^T3 \(work, open\)$/m);
	assert.match(list, /Members: m1 working \(K1\), m2 working \(K2\), m3 working \(K3\)\.$/);
	assert.ok(h.bus.calls.some((c) => c.probe && c.hook === "thread.read"), "list_threads probes thread.read");
	const tasks = A.listTasks(h.rt, "m1");
	assert.match(tasks, /^Plan revision 1\.$/m);
	assert.match(tasks, /^K3 "Test a" in_progress; owner m3; waits for K1; thread T4$/m);
});

test("open_thread: unknown type and task errors; allow opens and links; defer returns the request text", async () => {
	const h = await withPlan();
	await assert.rejects(tool(h.rt, "m1", "open_thread")({ type: "debate", title: "x", goal: "" }), /no thread type "debate". Types: general, work/);
	await assert.rejects(tool(h.rt, "m1", "open_thread")({ type: "work", title: "x", goal: "", tasks: ["K1"] }), /K1 already has thread T2/);
	const out = A.openThread(h.rt, MANAGER, { type: "work", title: "extra", goal: "g" }, "c");
	assert.equal(out, 'Opened T5 "extra" (work).');
	const ev = h.bus.real("thread.create").at(-1)!.fields;
	assert.deepEqual([ev.type, ev.title, ev.goal, ev.tasks, ev.thread], ["work", "extra", "g", [], null]);
	h.bus.policy = refuseOn("thread.create");
	(h.bus.policy as unknown) = (hook: string) => (hook === "thread.create" ? { effect: "defer", rule: "thread.create", reason: "ok?" } : undefined);
	assert.equal(A.openThread(h.rt, "m1", { type: "work", title: "mine", goal: "" }), "Request R1 sent to manager for approval; you will be told the answer.");
	assert.equal(h.rt.forum.threads().length, 5);
	// approved (F-19): stream B re-raises and calls applyApproved, which opens it as the requester
	assert.match(applyApproved(h.rt, h.rt.requests.all.get("R1")!), /Opened T6 "mine" \(work\)/);
	assert.equal(h.rt.forum.thread("T6").owner, "m1");
});

test("join_thread: self join raised with cause self; allow, refuse, defer; already a participant", async () => {
	const h = await withPlan();
	assert.equal(A.joinThreadTool(h.rt, "m2", { thread: "T2" }), "Joined T2.");
	assert.equal(h.bus.real("thread.join").at(-1)!.fields.cause, "self");
	assert.equal(A.joinThreadTool(h.rt, "m2", { thread: "T2" }), "You are already a participant of T2.");
	h.bus.policy = (hook) => (hook === "thread.join" ? { effect: "defer", rule: "thread.join", reason: "?" } : undefined);
	assert.match(A.joinThreadTool(h.rt, "m3", { thread: "T3" }), /Request R1 sent/);
	assert.ok(!h.rt.forum.isParticipant("T3", "m3"));
	applyApproved(h.rt, h.rt.requests.all.get("R1")!);
	assert.ok(h.rt.forum.isParticipant("T3", "m3"));
	h.bus.policy = refuseOn("thread.join");
	assert.throws(() => A.joinThreadTool(h.rt, "m3", { thread: "T2" }), RefusalError);
});

// ---------------------------------------------------------------------------------------------------------
// Task transitions (P-6, Q-M4-11)
// ---------------------------------------------------------------------------------------------------------

test("Q-M4-11 close_task: in_progress -> closed by the owner; the manager is told; next task in the result; second close is a no-op", async () => {
	const h = await withPlan();
	// give m1 a second task
	A.amendPlan(h.rt, MANAGER, { add_tasks: [{ title: "more a", goal: "", owner: "m1" }] });
	assert.equal(h.rt.plan.task("K4").state, "pending");
	h.bus.calls.length = 0;
	const out = A.closeTask(h.rt, "m1", { task: "K1", summary: "wrote a", evidence: "cat a.md: ok" }, "cc");
	assert.match(out, /^Closed K1; the manager has your report\. Your next task:\n\n/);
	assert.match(out, /K4/);
	const close = h.bus.real("task.close")[0]!.fields;
	assert.deepEqual([close.summary, close.evidence, close.owner, close.task], ["wrote a", "cat a.md: ok", "m1", "K1"]);
	assert.deepEqual(close.thread, { id: "T2", type: "work" });
	const closed = h.trace.of("task_closed")[0]!;
	assert.deepEqual([closed.task, closed.by, closed.summary, closed.evidence], ["K1", "m1", "wrote a", "cat a.md: ok"]);
	assert.deepEqual(h.deliveries.routed.find((r) => r.msg.kind === "task_closed")!.to, [MANAGER]);
	// P-8: task.start re-evaluated after the close; m1 got K4 at once
	assert.deepEqual(h.bus.calls.filter((c) => c.hook === "task.start").map((c) => c.fields.task), ["K4"]);
	assert.equal(h.rt.members.get("m1")!.current_task, "K4");
	assert.deepEqual(h.rt.members.get("m1")!.tasks_done, ["K1"]);
	assert.match(A.closeTask(h.rt, "m1", { task: "K1", summary: "again" }), /already closed/);
	// without another task
	assert.match(A.closeTask(h.rt, "m2", { task: "K2", summary: "b", evidence: undefined }), /no other task now: end your turn/);
	assert.equal(h.bus.real("task.close").at(-1)!.fields.evidence, null, "evidence is optional (T-4)");
	assert.equal(h.rt.members.get("m2")!.current_task, null);
});

test("Q-M4-11 close_task errors and the manager's closes (stalled -> closed)", async () => {
	const h = await withPlan();
	A.amendPlan(h.rt, MANAGER, { add_tasks: [{ title: "x", goal: "" }] });
	await assert.rejects(tool(h.rt, "m1", "close_task")({ task: "K4", summary: "x" }), /K4 is pending; only a task in progress can be closed/);
	await assert.rejects(tool(h.rt, "m1", "close_task")({ task: "K9", summary: "x" }), /No task "K9"/);
	h.bus.policy = refuseOn("task.close", "task.close", "owner only");
	await assert.rejects(tool(h.rt, "m2", "close_task")({ task: "K1", summary: "x" }), /Refused by the rulebook \(task.close\): owner only/);
	h.bus.policy = () => undefined;
	// stall K2 (kernel), then the manager closes it; the owner is told through routing
	const rec = h.rt.members.get("m2")!;
	const { stallTask } = await import("../src/member_loop.ts");
	stallTask(h.rt, rec, h.rt.plan.task("K2"), "stuck");
	assert.equal(h.rt.plan.task("K2").state, "stalled");
	assert.deepEqual(h.deliveries.routed.find((r) => r.msg.kind === "task_stalled")!.to, [MANAGER]);
	assert.equal(h.trace.of("task_stalled")[0]!.last_text, "stuck");
	await assert.rejects(tool(h.rt, "m2", "close_task")({ task: "K2", summary: "x" }), /K2 is stalled/);
	assert.equal(A.closeTask(h.rt, MANAGER, { task: "K2", summary: "verified myself" }), "Closed K2.");
	assert.equal(h.rt.plan.task("K2").closed_by, MANAGER);
});

test("Q-M4-4 (C's part) a deferred close puts the task in close_pending; rejection returns it to in_progress and wakes the owner; approval closes", async () => {
	const h = await withPlan({}, (hook) => (hook === "task.close" ? { effect: "defer", rule: "task.close", reason: "Close K1?" } : undefined));
	const out = A.closeTask(h.rt, "m1", { task: "K1", summary: "done" });
	assert.match(out, /^Request R1 sent to manager for approval; you will be told the answer\. K1 waits for the decision/);
	assert.equal(h.rt.plan.task("K1").state, "close_pending");
	assert.equal(h.rt.plan.currentTaskOf("m1")!.id, "K1");
	await assert.rejects(tool(h.rt, "m1", "close_task")({ task: "K1", summary: "x" }), /waiting for the manager's decision/);
	// rejected: back to in_progress, owner woken with the reason
	const m1 = h.rt.members.get("m1")!;
	m1.handle!.loop = null;
	m1.handle!.running = false;
	// the manager rejects through stream B's requests: the close handler restores the task (F-22)
	A.decide(h.rt, MANAGER, { request: "R1", decision: "reject", note: "add tests" });
	assert.equal(h.rt.requests.all.get("R1")!.state, "rejected");
	assert.equal(h.rt.plan.task("K1").state, "in_progress");
	assert.ok(m1.handle!.loop, "the owner's loop runs again");
	assert.equal(m1.state, "working");
	// a second deferred close, approved: the re-raise allows it and the kernel closes it as the requester (F-19)
	A.closeTask(h.rt, "m1", { task: "K1", summary: "done, with tests" });
	A.decide(h.rt, MANAGER, { request: "R2", decision: "approve" });
	assert.equal(h.rt.requests.all.get("R2")!.state, "approved");
	assert.equal(h.bus.real("task.close").at(-1)!.fields.approved && (h.bus.real("task.close").at(-1)!.fields.approved as { request: string }).request, "R2");
	assert.equal(h.rt.plan.task("K1").state, "closed");
	assert.equal(h.rt.plan.task("K1").closed_by, "m1");
});

test("Q-M4-11 assign_task: pending -> pending (new owner); in_progress -> pending (old owner told to stop, freed); errors", async () => {
	const h = await withPlan();
	h.bus.calls.length = 0;
	assert.equal(A.assignTask(h.rt, MANAGER, { task: "K1", owner: "m2", collaborators: ["m3"], instructions: "redo" }, "ca"), "Assigned K1 to m2.");
	const ev = h.bus.real("task.assign")[0]!.fields;
	assert.deepEqual([ev.assignee, ev.previous_owner, ev.claim], ["m2", "m1", false]);
	const t = h.rt.plan.task("K1");
	assert.deepEqual([t.state, t.owner, t.collaborators, t.instructions], ["pending", "m2", ["m3"], "redo"]);
	assert.equal(h.rt.members.get("m1")!.current_task, null, "the old owner is free");
	assert.ok(h.deliveries.delivered.some((d) => d.to === "m1" && /reassigned to m2 by manager; stop work on it/.test(d.line)));
	assert.ok(h.deliveries.routed.some((r) => r.msg.kind === "task_assigned" && r.to.includes("m2")));
	assert.equal(h.trace.of("task_assigned").at(-1)!.previous_owner, "m1");
	// m2 is busy with K2: K1 waits in its queue (P-7)
	assert.equal(h.rt.plan.currentTaskOf("m2")!.id, "K2");
	await assert.rejects(tool(h.rt, MANAGER, "assign_task")({ task: "K1", owner: "zed" }), /"zed" is not in the team/);
	A.closeTask(h.rt, "m2", { task: "K2", summary: "b" });
	assert.equal(h.rt.plan.currentTaskOf("m2")!.id, "K1", "the reassigned task starts when its new owner is free");
	A.closeTask(h.rt, "m2", { task: "K1", summary: "a" });
	await assert.rejects(tool(h.rt, MANAGER, "assign_task")({ task: "K1", owner: "m3" }), /K1 is closed; only a pending, stalled or in-progress task can be assigned/);
	assert.ok(!memberTools(h.rt, "m1").some((t) => t.name === "assign_task"));
});

test("Q-M4-11 reopen_task: closed -> pending via plan.amend (kind reopen_task); owner and started dependents' owners told", async () => {
	const h = await withPlan();
	A.closeTask(h.rt, "m1", { task: "K1", summary: "a" });
	h.bus.calls.length = 0;
	const out = A.reopenTask(h.rt, MANAGER, { task: "K1", reason: "tests fail" });
	assert.equal(out, "Reopened K1; m1 is told.");
	const amend = h.bus.real("plan.amend")[0]!.fields;
	assert.deepEqual(amend.change, { kind: "reopen_task", task: "K1", reason: "tests fail" });
	assert.deepEqual(h.trace.kinds().filter((k) => k === "plan_amended" || k === "task_reopened").slice(-2), ["plan_amended", "task_reopened"]);
	assert.equal(h.trace.of("plan_amended").at(-1)!.revision, 2);
	assert.equal(h.trace.of("task_reopened")[0]!.reason, "tests fail");
	assert.ok(h.deliveries.routed.some((r) => r.msg.kind === "task_reopened" && r.to.includes("m1")));
	assert.ok(h.deliveries.delivered.some((d) => d.to === "m3" && /\[K1\] reopened by manager: tests fail \(your task K3 depends on it\)/.test(d.line)));
	assert.equal(h.rt.plan.task("K1").reopened, 1);
	await assert.rejects(tool(h.rt, MANAGER, "reopen_task")({ task: "K2", reason: "x" }), /only a closed or stalled task can be reopened/);
	h.bus.policy = refuseOn("plan.amend");
	A.closeTask(h.rt, "m2", { task: "K2", summary: "b" });
	assert.throws(() => A.reopenTask(h.rt, MANAGER, { task: "K2", reason: "x" }), RefusalError);
});

test("amend_plan: each change decided separately; add_task with owner, cancel an in-progress task (owner freed), add_member; refusals listed", async () => {
	const h = await withPlan({}, (hook, ev) =>
		hook === "plan.amend" && (ev.change as { kind: string }).kind === "update_task" ? { effect: "refuse", rule: "plan.amend", reason: "no updates" } : undefined,
	);
	const out = A.amendPlan(h.rt, MANAGER, {
		add_members: [{ name: "m4", role_card: "reviewer" }],
		add_tasks: [{ title: "review", goal: "r", owner: "m4", labels: ["review"] }],
		update_tasks: [{ id: "K2", title: "B!" }],
		cancel_tasks: [{ id: "K3", reason: "not needed" }, { id: "K9", reason: "?" }],
	});
	const lines = out.split("\n");
	assert.equal(lines[0], "add member m4: Added member m4.");
	assert.equal(lines[1], "add task: Added K4 \"review\" (no owner yet). Assigned K4 to m4.");
	assert.match(lines[2]!, /^update K2: Refused by the rulebook \(plan.amend\): no updates/);
	assert.equal(lines[3], "cancel K3: Cancelled K3.");
	assert.match(lines[4]!, /^cancel K9: No task "K9"/);
	assert.deepEqual(h.bus.real("plan.amend").map((c) => (c.fields.change as { kind: string }).kind), ["add_member", "add_task", "update_task", "cancel_task"]);
	assert.equal(h.rt.plan.revision, 4, "three accepted changes");
	assert.equal(h.rt.members.get("m3")!.current_task, null, "an owner mid-task is freed by a cancel");
	assert.deepEqual(h.deliveries.routed.find((r) => r.msg.kind === "task_cancelled")!.to, ["m3"]);
	assert.equal(h.rt.members.get("m4")!.role_card, "reviewer");
	assert.equal(h.rt.plan.task("K4").owner, "m4");
	assert.equal(h.rt.plan.task("K4").state, "in_progress", "the new task starts for its free owner (spawned now)");
	assert.equal(h.trace.of("note").at(-1)!.text.startsWith("amend_plan: No task"), true);
});

test("claim_task and propose_task (member tools): claim raises task.assign with claim true; propose raises plan.amend add_task as the member", async () => {
	const h = await withPlan();
	assert.equal(A.proposeTask(h.rt, "m2", { title: "docs", goal: "d", depends_on: ["K1"], files: ["docs/**"] }), 'Added K4 "docs" (no owner yet).');
	const amend = h.bus.real("plan.amend")[0]!.fields;
	assert.deepEqual(amend.actor, { name: "m2", role: "member" });
	assert.equal((amend.change as { task: { owner: null } }).task.owner, null);
	assert.equal(h.rt.plan.task("K4").created_by, "m2");
	await assert.rejects(tool(h.rt, "m2", "claim_task")({ task: "K1" }), /owned by m1; only a pending task with no owner can be claimed/);
	assert.match(A.claimTask(h.rt, "m2", { task: "K4" }), /^Claimed K4; it starts when you are free/);
	const claim = h.bus.real("task.assign").at(-1)!.fields;
	assert.deepEqual([claim.assignee, claim.previous_owner, claim.claim], ["m2", null, true]);
	assert.equal(h.trace.of("task_assigned").at(-1)!.claim, true);
	// defer and refuse
	A.proposeTask(h.rt, "m3", { title: "e", goal: "", depends_on: [], files: [] });
	h.bus.policy = (hook) => (hook === "task.assign" ? { effect: "defer", rule: "task.assign", reason: "?" } : undefined);
	assert.match(A.claimTask(h.rt, "m3", { task: "K5" }), /Request R1 sent/);
	assert.equal(h.rt.plan.task("K5").owner, null);
	applyApproved(h.rt, h.rt.requests.all.get("R1")!);
	assert.equal(h.rt.plan.task("K5").owner, "m3");
	h.bus.policy = refuseOn("plan.amend", "plan.amend", "manager only");
	assert.throws(() => A.proposeTask(h.rt, "m3", { title: "f", goal: "" }), /Refused by the rulebook \(plan.amend\): manager only/);
	await assert.rejects(tool(h.rt, "m3", "propose_task")({ title: "../", goal: "", depends_on: [], files: ["/abs"] }), /absolute/);
});

test("close_thread and decide: errors; thread_closed routed to the participants", async () => {
	const h = await withPlan();
	A.joinThreadTool(h.rt, "m2", { thread: "T2" });
	assert.equal(A.closeThread(h.rt, MANAGER, { thread: "T2", summary: "merged" }), "Closed T2.");
	assert.equal(h.bus.real("thread.close")[0]!.fields.summary, "merged");
	assert.deepEqual(h.deliveries.routed.find((r) => r.msg.kind === "thread_closed")!.to, ["m1", "m2"]);
	assert.equal(h.trace.of("thread_closed")[0]!.thread.closing_summary, "merged");
	await assert.rejects(tool(h.rt, MANAGER, "close_thread")({ thread: "T2", summary: "x" }), /already closed/);
	h.bus.policy = refuseOn("thread.close");
	await assert.rejects(tool(h.rt, MANAGER, "close_thread")({ thread: "T3", summary: "x" }), /Refused by the rulebook \(thread.close\)/);
	await assert.rejects(tool(h.rt, MANAGER, "decide")({ request: "R7", decision: "approve" }), /No request "R7"/);
	assert.throws(() => A.decide(h.rt, MANAGER, { request: "R1", decision: "maybe" }), /approve" or "reject/);
});

// ---------------------------------------------------------------------------------------------------------
// Tool sets (T-1, T-4, T-5)
// ---------------------------------------------------------------------------------------------------------

test("Q-M4-14 tool sets: names match the guide's FORUM_TOOLS; schemas identical under two rulebooks; no assign_workers or finish; merge_member only under isolated", async () => {
	const a = await setup();
	const b = await setup({ forum: { "task.close": "evidence", "thread.post": "participants", "team.spawn": "upfront" } });
	const c = await setup({ forum: { workspace: "isolated" } });
	const names = (rt: ForumRuntime, who: string) => (who === MANAGER ? managerTools(rt, who) : memberTools(rt, who)).map((t) => t.name);
	const schemas = (rt: ForumRuntime, who: string) => JSON.stringify((who === MANAGER ? managerTools(rt, who) : memberTools(rt, who)).map((t) => [t.name, t.parameters]));
	assert.equal(schemas(a.rt, MANAGER), schemas(b.rt, MANAGER));
	assert.equal(schemas(a.rt, "m1"), schemas(b.rt, "m1"));
	const mgr = names(a.rt, MANAGER);
	const mem = names(a.rt, "m1");
	for (const gone of ["assign_workers", "finish", "merge_worker"]) assert.ok(!mgr.includes(gone) && !mem.includes(gone), gone);
	assert.ok(!mgr.includes("merge_member"));
	assert.ok(names(c.rt, MANAGER).includes("merge_member"));
	assert.ok(!mem.includes("decide") && !mem.includes("submit_plan") && !mem.includes("assign_task"), "members do not have the manager's tools");
	assert.ok(!mgr.includes("claim_task") && !mgr.includes("propose_task"));
	const guide = new Set(FORUM_TOOLS.map((t) => t.name));
	assert.deepEqual(new Set([...names(c.rt, MANAGER), ...mem]), guide);
	for (const t of FORUM_TOOLS) {
		const tools = [...managerTools(c.rt, MANAGER), ...memberTools(c.rt, "m1")];
		const def = tools.find((x) => x.name === t.name)!;
		const props = Object.keys((def.parameters as { properties: object }).properties).join(", ");
		const args = t.args.replace(/\?/g, "").replace(/\[\]/g, "");
		assert.equal(props, args, `${t.name} parameters match the guide's args`);
	}
});

test("merge_member (isolated, P0 single task): a member gets a worktree at spawn; close commits it; merge_member merges into the checkout", async () => {
	const h = await setup({ forum: { workspace: "isolated" } });
	A.submitPlan(h.rt, MANAGER, { tasks: [{ title: "a", goal: "", owner: "m1" }], team: [{ name: "m1" }] }, "cp");
	await settle(h.rt);
	const rec = h.rt.members.get("m1")!;
	assert.equal(rec.branch, "decorum/m1");
	assert.match(rec.cwd!, /worktrees\/m1$/);
	assert.equal(h.trace.of("member_spawned")[0]!.branch, "decorum/m1");
	const { writeFileSync, existsSync } = await import("node:fs");
	writeFileSync(`${rec.cwd}/a.md`, "a\n");
	A.closeTask(h.rt, "m1", { task: "K1", summary: "wrote a" });
	assert.match(A.mergeMember(h.rt, MANAGER, { member: "m1" }), /^Merged decorum\/m1/);
	assert.ok(existsSync(`${h.rt.o.repo}/a.md`));
	assert.throws(() => A.mergeMember(h.rt, MANAGER, { member: "m9" }), /No member "m9" with a branch/);
});
