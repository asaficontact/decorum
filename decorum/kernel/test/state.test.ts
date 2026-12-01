// The kernel's state-view builder (state.ts part 2, M4 v2): the plan, members (unspawned included, with role
// cards), threads with their type and tasks, post metadata, usage by member and by task, pending requests,
// decisions and effects (S-1 to S-10c), and pi's bash exit code.

import assert from "node:assert/strict";
import { test } from "node:test";
import type { RulebookView } from "../src/api.ts";
import { currentBrief } from "../src/faux.ts";
import { bashExitCode, forumHookHost } from "../src/hooks.ts";
import { liveMembers } from "../src/member_loop.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import { buildStateData, stateViewFromData } from "../src/state.ts";
import type { ForumRuntime } from "../src/trial.ts";
import type { Policy } from "./helpers.ts";
import { call, plan, planTask, runTrial, say } from "./helpers.ts";

const view: RulebookView = { name: "t", description: "", limits: { usd_per_trial: 10, wall_clock_sec: 600 }, forum: { "team.max": 6 }, thread_types: {}, norms: "" };
const start = Date.parse("2026-12-02T12:00:00.000Z");

test("buildStateData (v2): clock, limits, plan, members, threads, posts, usage by member and task, requests, decisions, effects", () => {
	const task = { id: "K1", title: "t", goal: "g", labels: [], owner: "m1", collaborators: [], depends_on: [], files: [], thread: "T2", state: "in_progress" as const, created_by: "manager", started_at: "2026-12-02T12:00:30.000Z", closed_at: null, closed_by: null, summary: null, evidence: null, reopened: 0 };
	const m = (name: string, state: "working" | "unspawned") => ({ name, role_card: null, persona: "", state, current_task: state === "working" ? "K1" : null, tasks_done: [], tasks_touched: [], files_touched: [], spawned_at: null, last_active_at: null, idle_turns: 0 });
	const data = buildStateData({
		nowMs: start + 90_000,
		startedAtMs: start,
		manager: "manager",
		rulebook: view,
		plan: { revision: 1, submitted: true, tasks: { K1: task } },
		members: [m("m1", "working"), m("m2", "unspawned")],
		threads: [{ id: "T2", type: "work", title: "t", goal: "g", owner: "manager", participants: ["manager", "m1"], tasks: ["K1"], status: "open", opened_at: "2026-12-02T12:00:01.000Z" }],
		posts: () => [
			{ id: "P1", author: "m1", at: "2026-12-02T12:00:05.000Z", kind: "question", mentions: ["m2"], chars: 9 },
			{ id: "P2", author: "manager", at: "2026-12-02T12:00:06.000Z", kind: "answer", mentions: [], chars: 2 },
		],
		usage: new Map([["manager", { usd: 1.5, llm_calls: 3 }], ["m1", { usd: 0.5, llm_calls: 2 }]]),
		usageByTask: new Map([["K1", { usd: 0.5, llm_calls: 2 }]]),
		requests: [{ id: "R1", hook: "task.close", requester: "m1", approver: "manager", rule: "task.close", opened_at: "2026-12-02T12:01:00.000Z" }],
		decisions: [{ seq: 7, at: "2026-12-02T12:01:00.000Z", rule: "task.close", hook: "task.close", effect: "defer", actor: { name: "m1", role: "member" }, task: "K1", thread: "T2" }],
		effects: new Map([["task.close", [{ seq: 7, at: "2026-12-02T12:01:00.000Z", hook: "task.close", effect: "defer", recipients: ["m1"], task: "K1", thread: "T2" }]]]),
		toolCalls: new Map([["m1", [{ seq: 4, at: "2026-12-02T12:00:04.000Z", tool: "read", paths: ["a.py"], mutating: false, is_error: false, exit_code: null, task: "K1", command: "" }]]]),
	});
	assert.deepEqual(data.clock, { now: "2026-12-02T12:01:30.000Z", started_at: "2026-12-02T12:00:00.000Z", elapsed_sec: 90 });
	assert.deepEqual(data.limits, { usd_per_trial: 10, wall_clock_sec: 600, spent_usd: 2, remaining_usd: 8, remaining_sec: 510 });
	assert.deepEqual(data.usage.trial, { usd: 2, llm_calls: 5, elapsed_sec: 90 });
	assert.deepEqual(data.usage.by_task, { K1: { usd: 0.5, llm_calls: 2, elapsed_sec: 60 } });
	assert.deepEqual(Object.keys(data.members), ["m1", "m2"], "the manager is not a member");
	assert.equal(data.members.m2!.state, "unspawned");
	assert.deepEqual(data.threads.T2, {
		id: "T2", type: "work", title: "t", goal: "g", owner: "manager", participants: ["manager", "m1"], tasks: ["K1"], status: "open",
		posts: 2, posts_by: { m1: 1, manager: 1 }, last_post_at: "2026-12-02T12:00:06.000Z", opened_at: "2026-12-02T12:00:01.000Z",
	});
	const state = stateViewFromData(structuredClone(data), Date.parse);
	assert.equal(state.task("K1")!.state, "in_progress");
	assert.equal(state.requests[0]!.id, "R1");
	assert.equal(state.decisions[0]!.effect, "defer");
	assert.deepEqual(state.effects("task.close").map((e) => e.recipients), [["m1"]]);
	assert.equal(state.posts("T2")[0]!.kind, "question");
	assert.equal(state.toolCalls("m1")[0]!.task, "K1");
	assert.equal(state.member("manager"), null);
	assert.deepEqual(state.tasksOf("m1").map((t) => t.id), ["K1"]);
});

test("history lists are capped at STATE_HISTORY_MAX (the latest kept)", () => {
	const effects = Array.from({ length: 250 }, (_, i) => ({ seq: i, at: "", hook: "tool.call" as const, effect: "refuse" as const, recipients: [], task: null, thread: null }));
	const data = buildStateData({
		nowMs: start, startedAtMs: start, manager: "manager", rulebook: view, plan: { revision: 0, submitted: false, tasks: {} }, members: [], threads: [], posts: () => [],
		usage: new Map(), usageByTask: new Map(), requests: [], decisions: [], effects: new Map([["r", effects]]), toolCalls: new Map(),
	});
	assert.equal(data.effects.r!.length, 200);
	assert.equal(data.effects.r![0]!.seq, 50);
});

test("a bash call's exit code is read from pi's result text (pi reports no structured code)", () => {
	const res = (text: string) => ({ content: [{ type: "text", text }], details: {} });
	assert.equal(bashExitCode(false, res("ok\n")), 0);
	assert.equal(bashExitCode(true, res("boom\n\nCommand exited with code 3")), 3);
	assert.equal(bashExitCode(true, res("Command exited with code 127\n")), 127);
	assert.equal(bashExitCode(true, res("Command timed out after 30 seconds")), null);
	assert.equal(bashExitCode(true, null), null);
});

// The forum v2 successor of the base-0 state-forum test (W4.22): during a whole base-1 trial, at every model call and
// every trace event, the state view the rules read agrees with the kernel: its live members (working or waiting)
// are member_loop.ts liveMembers(), its members are the kernel's member records, its tasks the plan's, and the
// live cap the rule enforces (team.max_live: 2) holds in the view.
test("during a trial, the state view's members, live members and tasks equal the kernel's, at every model call and trace event", async () => {
	let rt: ForumRuntime | null = null;
	const samples: Array<{ live: number; liveMembers: number; members: string; kernelMembers: string; tasks: string; kernelTasks: string }> = [];
	const sample = () => {
		if (rt === null) return;
		const data = forumHookHost(rt).stateData({ decisions: [], effects: new Map(), usageByTask: new Map() });
		const states = Object.values(data.members).map((m) => m.state);
		samples.push({
			live: states.filter((s) => s === "working" || s === "waiting").length,
			liveMembers: liveMembers(rt),
			members: Object.entries(data.members).map(([n, m]) => `${n}:${m.state}`).sort().join(","),
			kernelMembers: [...rt.members.values()].map((m) => `${m.name}:${m.state}`).sort().join(","),
			tasks: Object.entries(data.plan.tasks).map(([id, t]) => `${id}:${t.state}`).sort().join(","),
			kernelTasks: [...rt.plan.tasks.values()].map((t) => `${t.id}:${t.state}`).sort().join(","),
		});
	};
	const member: Policy = ({ seen, made }) => {
		sample();
		const brief = currentBrief(seen);
		if (brief === null) return say("no task yet");
		if (!(made ?? []).some((c) => c.tool === "close_task" && c.input.task === brief.task)) return call("close_task", { task: brief.task, summary: "done", evidence: "$ true\nok" });
		return say("ok");
	};
	const { summary } = await runTrial(
		{
			manager: ({ step, seen }) => {
				sample();
				if (step === 0) return call("submit_plan", plan([planTask("m1"), planTask("m2"), planTask("m3")], ["m1", "m2", "m3"]));
				if (!["K1", "K2", "K3"].every((k) => seen.includes(`[${k}] closed by`))) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			m1: member,
			m2: member,
			m3: member,
		},
		{ set: { "forum.team.min": 0, "forum.team.max_live": 2 }, extra: { scheduler: new ManualScheduler() }, onRuntime: (r) => {
			rt = r;
			r.trace.subscribe(() => sample());
		} },
	);
	assert.equal((summary as unknown as { end_reason: string }).end_reason, "manager_done");
	assert.ok(samples.length > 10);
	for (const s of samples) {
		assert.equal(s.live, s.liveMembers, JSON.stringify(s));
		assert.equal(s.members, s.kernelMembers, JSON.stringify(s));
		assert.equal(s.tasks, s.kernelTasks, JSON.stringify(s));
		assert.ok(s.live <= 2, `team.max_live 2 holds in the view: ${JSON.stringify(s)}`);
	}
	const seen = new Set(samples.flatMap((s) => s.members.split(",").map((x) => x.split(":")[1])));
	for (const state of ["unspawned", "working", "idle"]) assert.ok(seen.has(state), `${state} was sampled: ${[...seen]}`);
	assert.ok(samples.some((s) => s.live === 2), "two members were live at once");
});
