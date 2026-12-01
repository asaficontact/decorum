// The kernel's state-view builder (state.ts part 2, W1.5): what M1 fills and what it leaves present and empty, and
// that member states reproduce the counts the worker caps were checked against before the hook bus: live members
// (working or waiting) = liveWorkers(), members = totalWorkers.

import assert from "node:assert/strict";
import { test } from "node:test";
import type { RulebookView } from "../src/api.ts";
import { liveWorkers } from "../src/agents.ts";
import { bashExitCode, forumHookHost } from "../src/hooks.ts";
import { BASE_RULEBOOK, legacyRulebookView } from "../src/rulebook.ts";
import type { StateAgent } from "../src/state.ts";
import { buildStateData, memberState, stateViewFromData } from "../src/state.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import type { ForumRuntime } from "../src/trial.ts";
import { call, runTrial, say } from "./helpers.ts";

const agent = (o: Partial<StateAgent> = {}): StateAgent => ({ role: "worker", loop: null, waiting: null, nudges: 0, usage: { costUsd: 0, llmCalls: 0 }, ...o });

test("member states: unspawned, working, waiting, idle, stopped", () => {
	assert.equal(memberState(undefined, "working"), "unspawned");
	assert.equal(memberState(agent({ loop: Promise.resolve() }), "working"), "working");
	assert.equal(memberState(agent({ loop: Promise.resolve(), waiting: () => undefined }), "working"), "waiting");
	assert.equal(memberState(agent(), "finished"), "idle");
	assert.equal(memberState(agent(), "stopped"), "stopped");
});

test("buildStateData fills today's fields and leaves plan, requests and by_task present and empty", () => {
	const view: RulebookView = { ...legacyRulebookView(BASE_RULEBOOK), limits: { usd_per_trial: 10, wall_clock_sec: 600 } };
	const start = Date.parse("2026-12-02T12:00:00.000Z");
	const data = buildStateData({
		nowMs: start + 90_000,
		startedAtMs: start,
		manager: "authority",
		rulebook: view,
		threads: [{ id: "T1", title: "t", goal: "g", owner: "authority", participants: ["authority", "w1"], status: "open", openedAt: "2026-12-02T12:00:01.000Z" }],
		posts: () => [
			{ id: "P1", author: "w1", text: "hello @w2", mentions: ["w2"], at: "2026-12-02T12:00:05.000Z" },
			{ id: "P2", author: "authority", text: "ok", mentions: [], at: "2026-12-02T12:00:06.000Z" },
			{ id: "P3", author: "w1", text: "done", mentions: [], at: "2026-12-02T12:00:07.000Z" },
		],
		assignments: [
			{ worker: "w1", persona: "p1", status: "working", assignedAt: "2026-12-02T12:00:02.000Z" },
			{ worker: "w2", persona: "p2", status: "working", assignedAt: "2026-12-02T12:00:03.000Z" },
		],
		agents: new Map([
			["authority", agent({ role: "authority", usage: { costUsd: 1.5, llmCalls: 3 } })],
			["w1", agent({ loop: Promise.resolve(), usage: { costUsd: 0.5, llmCalls: 2 } })],
		]),
		decisions: [],
		toolCalls: new Map([["w1", [{ seq: 4, at: "2026-12-02T12:00:04.000Z", tool: "read", paths: ["a.py"], mutating: false, is_error: false, exit_code: null, task: null, command: "" }]]]),
	});
	assert.deepEqual(data.clock, { now: "2026-12-02T12:01:30.000Z", started_at: "2026-12-02T12:00:00.000Z", elapsed_sec: 90 });
	assert.deepEqual(data.limits, { usd_per_trial: 10, wall_clock_sec: 600, spent_usd: 2, remaining_usd: 8, remaining_sec: 510 });
	assert.deepEqual(data.plan, { revision: 0, submitted: false, tasks: {} });
	assert.deepEqual(data.requests, []);
	assert.deepEqual(data.effects, {});
	assert.deepEqual(data.usage.by_task, {});
	assert.deepEqual(data.usage.trial, { usd: 2, llm_calls: 5, elapsed_sec: 90 });
	assert.deepEqual(Object.keys(data.members), ["w1", "w2"], "the manager is not a member");
	assert.deepEqual([data.members.w1!.state, data.members.w2!.state, data.members.w2!.spawned_at], ["working", "unspawned", null]);
	assert.deepEqual(data.threads.T1, {
		id: "T1", type: "legacy", title: "t", goal: "g", owner: "authority", participants: ["authority", "w1"], tasks: [], status: "open",
		posts: 3, posts_by: { w1: 2, authority: 1 }, last_post_at: "2026-12-02T12:00:07.000Z", opened_at: "2026-12-02T12:00:01.000Z",
	});
	assert.deepEqual(data.posts.T1![0], { id: "P1", author: "w1", at: "2026-12-02T12:00:05.000Z", kind: "note", mentions: ["w2"], chars: 9 });
	assert.equal(data.rulebook.forum["budget.max_live_workers"], 4);
	const state = stateViewFromData(structuredClone(data), Date.parse);
	assert.equal(state.toolCalls("w1").length, 1);
	assert.equal(state.member("authority"), null);
	assert.equal(state.thread("T1")!.posts, 3);
});

test("legacyRulebookView keeps the limits as the rulebook holds them (a $0 cap included) and maps budget keys", () => {
	const view = legacyRulebookView({ ...BASE_RULEBOOK, budget: { ...BASE_RULEBOOK.budget, usd_per_trial: 0, wall_clock_sec: null } });
	assert.deepEqual(view.limits, { usd_per_trial: 0, wall_clock_sec: null });
	assert.deepEqual(view.forum, {
		visibility: "all", posting: "all", workspace: "shared", closing: "self", authority: "manager",
		"budget.max_live_workers": 4, "budget.max_workers_total": 6, "budget.min_workers_total": 3,
	});
	assert.deepEqual(view.thread_types, {});
});

test("a bash call's exit code is read from pi's result text (pi reports no structured code)", () => {
	const res = (text: string) => ({ content: [{ type: "text", text }], details: {} });
	assert.equal(bashExitCode(false, res("ok\n")), 0);
	assert.equal(bashExitCode(true, res("boom\n\nCommand exited with code 3")), 3);
	assert.equal(bashExitCode(true, res("Command exited with code 127\n")), 127);
	assert.equal(bashExitCode(true, res("Command timed out after 30 seconds")), null);
	assert.equal(bashExitCode(true, null), null);
});
