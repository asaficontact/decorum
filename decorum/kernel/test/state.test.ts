// The kernel's state-view builder (state.ts part 2, M4 v2): the plan, members (unspawned included, with role
// cards), threads with their type and tasks, post metadata, usage by member and by task, pending requests,
// decisions and effects (S-1 to S-10c), and pi's bash exit code.

import assert from "node:assert/strict";
import { test } from "node:test";
import type { RulebookView } from "../src/api.ts";
import { bashExitCode } from "../src/hooks.ts";
import { buildStateData, stateViewFromData } from "../src/state.ts";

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
