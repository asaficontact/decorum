// Member lifecycle and the manager loop (W4.11; Q-M4-12, Q-M4-16, Q-M4-22 C's part, Q-M4-17 C's part): whole forum
// trials with scripted agents on pi's faux provider (real pi sessions, identified by the TP-10 marker), and unit
// checks on fake sessions. The ports to streams B and D are the fakes of test/fake-forum.ts.

import assert from "node:assert/strict";
import { readdirSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import type { Context } from "@earendil-works/pi-ai";
import { MANAGER } from "../src/constants.ts";
import { inboxOf } from "../src/delivery.ts";
import { liveMembers, onMemberIdle, wakeMember } from "../src/member_loop.ts";
import type { ManualScheduler } from "../src/scheduler.ts";
import * as A from "../src/tools/actions.ts";
import { trialStartedEvent } from "../src/trace.ts";
import type { FakePolicy, Harness, HarnessOptions } from "./fake-forum.ts";
import { addManager, harness, settle } from "./fake-forum.ts";
import type { Policy } from "./helpers.ts";
import { call, say } from "./helpers.ts";

const textOf = (m: { content: unknown }): string =>
	typeof m.content === "string" ? m.content : Array.isArray(m.content) ? (m.content as { text?: string }[]).map((c) => c.text ?? "").join("\n") : "";

/**
 * The tool name of the agent's last tool result, and its text; a forum message steered in after a tool result
 * (mid-turn) is skipped, a forum digest that started a new turn is returned as a prompt (tool null).
 */
function lastResult(ctx: Context): { tool: string | null; text: string } {
	const ms = ctx.messages as unknown as { role: string; toolName?: string; content: unknown }[];
	for (let i = ms.length - 1; i >= 0; i--) {
		const m = ms[i]!;
		if (m.role === "toolResult") return { tool: m.toolName ?? null, text: textOf(m) };
		if (m.role === "user") {
			const steered = /^\[forum\]/.test(textOf(m)) && ms[i - 1]?.role === "toolResult";
			if (!steered) return { tool: null, text: textOf(m) };
		}
	}
	return { tool: null, text: "" };
}

/** The task id of the member's latest brief (a `[brief] Task Kn` prompt, or a close_task result handing the next one). */
function currentTask(ctx: Context): string | null {
	const ms = ctx.messages as unknown as { role: string; toolName?: string; content: unknown }[];
	for (let i = ms.length - 1; i >= 0; i--) {
		const k = /\[brief\] Task (K\d+)/.exec(textOf(ms[i]!));
		if (k && (ms[i]!.role === "user" || ms[i]!.toolName === "close_task")) return k[1]!;
	}
	return null;
}

/** A member that writes a file, posts in the general thread, and closes its task with evidence; then stops. */
function worker(name: string): Policy {
	return ({ ctx }) => {
		const last = lastResult(ctx);
		const task = currentTask(ctx);
		if (last.tool === "close_task" && !/Your next task/.test(last.text)) return say(`Done with my work.`);
		if (last.tool === null && /^\[forum\]/.test(last.text)) return say("Noted.");
		if (last.tool === null || last.tool === "close_task") return call("write", { path: `DECORUM_${name}_${task}.md`, content: `${name} ${task}\n` });
		if (last.tool === "write") return call("post", { thread: "T1", text: `${name} wrote ${task}` });
		if (last.tool === "post") return call("close_task", { task, summary: `${name} did ${task}`, evidence: "cat the file: it is there" });
		return say("?");
	};
}

const PLAN = {
	tasks: [
		{ title: "a", goal: "a", instructions: "write a", owner: "m1" },
		{ title: "b", goal: "b", instructions: "write b", owner: "m2" },
		{ title: "c", goal: "c", instructions: "write c", owner: "m3", depends_on: ["K1"] },
	],
	team: [{ name: "m1", role_card: "implementer" }, { name: "m2", role_card: "implementer" }, { name: "m3", role_card: "tester" }],
	threads: [
		{ type: "work", title: "a", goal: "a", tasks: ["K1"] },
		{ type: "work", title: "b", goal: "b", tasks: ["K2"] },
		{ type: "work", title: "c", goal: "c", tasks: ["K3"] },
	],
};

/** The manager: submits the plan, waits until every task is closed, closes the work threads, ends. */
function manager(plan: unknown = PLAN, closes = ["K1", "K2", "K3"]): Policy {
	return ({ step, seen }) => {
		if (step === 0) return call("submit_plan", plan as Record<string, unknown>);
		const done = closes.every((k) => new RegExp(`\\[${k}\\] closed by`).test(seen));
		if (!done) return call("wait", { timeout_sec: 600 });
		if (!/Closed T2\./.test(seen)) return call("close_thread", { thread: "T2", summary: "done" });
		return say("Every task is closed and verified.");
	};
}

async function trial(policies: Record<string, Policy>, opts: HarnessOptions = {}, policy?: FakePolicy): Promise<Harness & { summary: { end_reason: string; members: { name: string; tasks: string[]; session_file: string | null; state: string }[] } }> {
	const h = await harness({ ...opts, policies });
	if (policy) h.bus.policy = policy;
	await h.rt.run();
	return { ...h, summary: h.summaries[0] as never };
}

test("Q-M4-12 a forum trial: spawn at first started task, one session per member, a member's second task in the same session; manager_done", async () => {
	const plan = { ...PLAN, tasks: [...PLAN.tasks, { title: "a2", goal: "a2", instructions: "write a2", owner: "m1" }] };
	const h = await trial({ manager: manager(plan, ["K1", "K2", "K3", "K4"]), m1: worker("m1"), m2: worker("m2"), m3: worker("m3") });
	assert.equal(h.summary.end_reason, "manager_done");
	for (const k of ["K1", "K2", "K3", "K4"]) assert.equal(h.rt.plan.task(k).state, "closed", k);
	// each member spawned once, at its first started task (on_assign)
	assert.deepEqual(h.trace.of("member_spawned").map((e) => e.member).sort(), ["m1", "m2", "m3"]);
	assert.equal(h.bus.real("member.spawn").length, 3);
	// one session file per agent; m1's K4 ran in its first session, which holds K1's work too
	const sessions = join(h.rt.o.outDir, "sessions");
	for (const a of ["manager", "m1", "m2", "m3"]) assert.equal(readdirSync(join(sessions, a)).length, 1, a);
	const m1 = h.summary.members.find((m) => m.name === "m1")!;
	assert.deepEqual(m1.tasks, ["K1", "K4"]);
	assert.equal(m1.state, "idle");
	assert.ok(m1.session_file?.startsWith("sessions/m1/"));
	const m1Session = h.rt.agents.get("m1")!.session.messages.map((m) => JSON.stringify(m)).join("\n");
	assert.match(m1Session, /DECORUM_m1_K1/);
	assert.match(m1Session, /DECORUM_m1_K4/);
	// K3 started only after K1 closed? (task.start any: it may start at once; the trace orders start after spawn)
	const kinds = h.trace.kinds();
	assert.equal(kinds[0], "trial_started");
	assert.ok(kinds.indexOf("plan_submitted") < kinds.indexOf("member_spawned"));
	// H-17: tool.call is raised before forum tools too
	const tools = new Set(h.bus.real("tool.call").map((c) => c.fields.tool));
	for (const t of ["submit_plan", "wait", "write", "post", "close_task", "close_thread"]) assert.ok(tools.has(t), t);
	// the manager's trial.end was evaluated once and allowed
	assert.equal(h.bus.real("trial.end").length, 1);
	assert.deepEqual(h.bus.real("trial.end")[0]!.fields.open_tasks, []);
	assert.equal(h.bus.real("trial.end")[0]!.at!.tool, "end_turn");
});

test("Q-M4-12 H-10: member.idle each idle turn, the kernel nudge on turns 1..N-1, stall at N = member.idle_turns (three model calls)", async () => {
	const h = await trial({
		manager: ({ step, seen }) => (step === 0 ? call("submit_plan", { tasks: [{ title: "a", goal: "a", owner: "m1" }], team: [{ name: "m1" }] }) : /stopped without closing/.test(seen) ? say("m1 stalled; ending.") : call("wait", {})),
		m1: () => say("Thinking about it."),
	});
	assert.equal(h.summary.end_reason, "manager_done");
	const idles = h.bus.real("member.idle").map((c) => c.fields.consecutive);
	assert.deepEqual(idles, [1, 2, 3]);
	assert.equal(h.bus.real("member.idle")[0]!.fields.last_text, "Thinking about it.");
	assert.equal(h.rt.agents.get("m1")!.usage.llmCalls, 3);
	assert.equal(h.rt.plan.task("K1").state, "stalled");
	const stalled = h.trace.of("task_stalled")[0]!;
	assert.deepEqual([stalled.task, stalled.member, stalled.last_text], ["K1", "m1", "Thinking about it."]);
	assert.deepEqual(h.deliveries.routed.find((r) => r.msg.kind === "task_stalled")!.to, [MANAGER]);
	const prompts = h.rt.agents.get("m1")!.session.messages.filter((m) => m.role === "user").map((m) => JSON.stringify(m.content));
	assert.equal(prompts.length, 3, "brief, then two nudges");
	assert.match(prompts[1]!, /K1/);
	// idle_turns 2 stalls after two calls
	const h2 = await trial(
		{
			manager: ({ step, seen }) => (step === 0 ? call("submit_plan", { tasks: [{ title: "a", goal: "a", owner: "m1" }], team: [{ name: "m1" }] }) : /stopped without closing/.test(seen) ? say("end") : call("wait", {})),
			m1: () => say("hm"),
		},
		{ forum: { "member.idle_turns": 2 } },
	);
	assert.equal(h2.rt.agents.get("m1")!.usage.llmCalls, 2);
});

test("Q-M4-16 trial.end refused sends the manager back with the refusal; the wake limit is checked before the decision is recorded", async () => {
	let refusals = 1;
	const h = await trial({ manager: ({ step }) => (step === 0 ? say("I am done.") : say("Done now.")) }, {}, (hook) =>
		hook === "trial.end" && refusals-- > 0 ? { effect: "refuse", rule: "team.min", reason: "start at least 3 members" } : undefined,
	);
	assert.equal(h.summary.end_reason, "manager_done");
	assert.equal(h.bus.real("trial.end").length, 2);
	const prompts = h.rt.agents.get(MANAGER)!.session.messages.filter((m) => m.role === "user").map((m) => JSON.stringify(m.content));
	assert.match(prompts[1]!, /Refused by the rulebook \(team\.min\): start at least 3 members/);
	assert.equal(h.rt.authorityWakes, 1);
	// always refused, with a wake limit of 2: the trial ends with manager_wake_limit after two sent-backs
	const h3 = await harness({ policies: { manager: () => say("done") } });
	h3.bus.policy = (hook) => (hook === "trial.end" ? { effect: "refuse", rule: "trial.end", reason: "tasks open" } : undefined);
	(h3.rt.o as { maxAuthorityWakes: number }).maxAuthorityWakes = 2;
	await h3.rt.run();
	assert.equal((h3.summaries[0] as { end_reason: string }).end_reason, "manager_wake_limit");
	assert.equal(h3.bus.real("trial.end").length, 3, "two sent back, the third evaluation hits the limit");
	assert.equal(h3.rt.agents.get(MANAGER)!.usage.llmCalls, 3);
});

test("Q-M4-16 the manager ending its turn while a member is working or waiting does not end the trial", async () => {
	let managerTurns = 0;
	const h = await trial({
		manager: ({ step }) => {
			managerTurns++;
			return step === 0 ? call("submit_plan", { tasks: [{ title: "a", goal: "a", owner: "m1" }], team: [{ name: "m1" }] }) : say("ok");
		},
		m1: worker("m1"),
	});
	assert.equal(h.summary.end_reason, "manager_done");
	assert.equal(h.rt.plan.task("K1").state, "closed", "the trial ran until the member closed its task");
	assert.ok(managerTurns >= 3, "the manager was woken by the close");
	assert.equal(h.bus.real("trial.end").length, 1);
});

test("Q-M4-12 / invariant 9: a delivery to an unspawned member is held and arrives after spawn; a refused task.start is retried as a probe", async () => {
	const h = await trial(
		{
			manager: ({ step, seen }) => {
				if (step === 0) return call("submit_plan", { tasks: [{ title: "a", goal: "a", owner: "m1" }, { title: "b", goal: "b", owner: "m2", depends_on: ["K1"] }], team: [{ name: "m1" }, { name: "m2" }] });
				if (step === 1) return call("post", { thread: "T1", text: "@m2 use the helper in util.py" });
				return /\[K2\] closed by/.test(seen) ? say("all done") : call("wait", {});
			},
			m1: worker("m1"),
			m2: worker("m2"),
		},
		{},
		(hook, ev, probe) => (hook === "task.start" && (ev.open_dependencies as string[]).length ? { effect: "refuse", rule: "task.start", reason: `waits for ${(ev.open_dependencies as string[]).join(", ")}` } : (void probe, undefined)),
	);
	assert.equal(h.summary.end_reason, "manager_done");
	// K2's start was refused once for real, then retried
	const starts = h.bus.calls.filter((c) => c.hook === "task.start" && c.fields.task === "K2");
	assert.equal(starts.filter((c) => !c.probe && c.fields.open_dependencies && (c.fields.open_dependencies as string[]).length).length, 1, "one real refusal per distinct reason");
	assert.ok(starts.some((c) => c.probe), "retried as a probe");
	assert.equal(h.trace.of("task_started").find((e) => e.task === "K2")!.member, "m2");
	// the manager's post reached m2 although it was unspawned when posted: in its first prompt
	const first = h.rt.agents.get("m2")!.session.messages.find((m) => m.role === "user")!;
	assert.match(JSON.stringify(first.content), /use the helper in util\.py/);
	assert.ok(h.deliveries.routed.some((r) => r.msg.kind === "post" && r.to.includes("m2")), "routed to m2 while it was unspawned");
});

// ---------------------------------------------------------------------------------------------------------
// Unit checks on fake sessions
// ---------------------------------------------------------------------------------------------------------

async function started(opts: HarnessOptions = {}, policy?: FakePolicy): Promise<Harness> {
	const h = await harness(opts);
	if (policy) h.bus.policy = policy;
	addManager(h.rt);
	h.rt.trace.emit(trialStartedEvent(h.rt));
	(h.rt as unknown as { startForum(): void }).startForum();
	return h;
}

test("Q-M4-22 invariant 8: spawns in one action respect the live cap (marked live before any await) and reuse no name; the held start fires when a slot frees", async () => {
	const h = await started({}, (hook, ev) => {
		if (hook !== "member.spawn") return undefined;
		return liveMembers(rtRef!) >= 2 ? { effect: "refuse", rule: "team.max_live", reason: `at most 2 live; ${(ev.members as { name: string }[])[0]!.name} waits` } : undefined;
	});
	const rtRef = h.rt;
	A.submitPlan(h.rt, MANAGER, { tasks: [{ title: "a", goal: "", owner: "m1" }, { title: "b", goal: "", owner: "m2" }, { title: "c", goal: "", owner: "m3" }], team: [{}, {}, {}] }, "cp");
	assert.equal(liveMembers(h.rt), 2);
	assert.equal(h.rt.members.get("m3")!.state, "unspawned");
	assert.equal(h.rt.plan.task("K3").state, "pending");
	await settle(h.rt);
	assert.deepEqual(h.trace.of("member_spawned").map((e) => e.member), ["m1", "m2"]);
	assert.equal(new Set(h.rt.agents.keys()).size, h.rt.agents.size);
	// m1 closes: the retry spawns m3 (probe first, then the real raise)
	h.bus.calls.length = 0;
	A.closeTask(h.rt, "m1", { task: "K1", summary: "a" });
	// m1 is still in its turn (working, live): the retry's probe gives the same refusal, nothing is logged
	assert.deepEqual(h.bus.calls.filter((c) => c.hook === "member.spawn").map((c) => c.probe), [true]);
	assert.equal(h.rt.members.get("m3")!.state, "unspawned");
	// its turn ends (member loop end): idle, and onMemberIdle retries: probe allows, then the real raise
	const m1 = h.rt.members.get("m1")!;
	m1.handle!.loop = null;
	m1.handle!.running = false;
	m1.state = "idle";
	onMemberIdle(h.rt);
	assert.deepEqual(h.bus.calls.filter((c) => c.hook === "member.spawn").map((c) => c.probe), [true, true, false]);
	assert.equal(h.rt.members.get("m3")!.state, "working");
	assert.ok(h.rt.stats.peak_live_members <= 2 || h.rt.stats.peak_live_members === 2);
});

test("Q-M4-12 an idle member is woken by a delivery (member.resume); a refused resume keeps the mail and is retried when a slot frees", async () => {
	const h = await started();
	A.submitPlan(h.rt, MANAGER, { tasks: [{ title: "a", goal: "", owner: "m1" }, { title: "b", goal: "", owner: "m2" }], team: [{}, {}] }, "cp");
	await settle(h.rt);
	A.closeTask(h.rt, "m1", { task: "K1", summary: "a" });
	const m1 = h.rt.members.get("m1")!;
	// its (fake) turn ends: no loop, not running, idle
	m1.handle!.loop = null;
	m1.handle!.running = false;
	m1.state = "idle";
	h.bus.policy = (hook) => (hook === "member.resume" ? { effect: "refuse", rule: "team.max_live", reason: "no slot" } : undefined);
	A.post(h.rt, MANAGER, { thread: "T1", text: "@m1 one more thing" });
	assert.equal(m1.state, "idle");
	assert.equal(m1.resume_refused, "no slot");
	assert.equal(h.bus.real("member.resume")[0]!.fields.member, "m1");
	assert.equal(h.bus.real("member.resume")[0]!.fields.cause, "post");
	assert.equal(inboxOf(h.rt, "m1").length, 1, "the mail stays in the inbox");
	assert.equal(wakeMember(h.rt, "m1", "post"), false, "same reason on the probe: nothing logged, still held");
	assert.equal(h.bus.real("member.resume").length, 1);
	h.bus.policy = () => undefined;
	onMemberIdle(h.rt);
	assert.equal(m1.state, "working");
	assert.ok(m1.handle!.loop);
	assert.equal(m1.resume_refused, null);
	assert.equal(inboxOf(h.rt, "m1").length, 0, "the digest went into the prompt");
});

test("H-20 clock.tick every TICK_SEC of trial time on the scheduler, with elapsed_sec; none after the trial stops", async () => {
	const h = await started();
	const s = h.rt.scheduler as ManualScheduler;
	await s.advance(29_000);
	assert.equal(h.bus.real("clock.tick").length, 0);
	await s.advance(1_000);
	await s.advance(30_000);
	assert.deepEqual(h.bus.real("clock.tick").map((c) => c.fields.elapsed_sec), [30, 60]);
	assert.deepEqual(h.bus.real("clock.tick")[0]!.fields.actor, { name: "kernel", role: "kernel" });
	h.rt.stopped = "manager_done";
	await s.advance(60_000);
	assert.equal(h.bus.real("clock.tick").length, 2);
	assert.deepEqual(h.bus.real("trial.start").map((c) => c.fields.actor), [{ name: "kernel", role: "kernel" }]);
});
