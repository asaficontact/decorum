// Trace schema 2 against the frozen schema (Q-M4-20, TR-1..TR-7; W4.16): every event kind the kernel can emit
// (the TS union NewSchema2Event, one sample per kind, checked exhaustive by the type checker) validates against
// trace.schema.json `$defs/event` after TraceLog.emit adds seq and at, and the union's kinds are exactly the
// schema's; buildSummary2's output validates against `$defs/summary` under each validity and rule mode; the events
// the D call sites emit themselves (trial_started, limit_stop, note) validate; a comparison-mode summary's TR-7
// fields validate against `$defs/comparison_summary_validity`.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { stop } from "../src/limits.ts";
import type { EventOf, NewSchema2Event, Schema2Kind, TraceRulebook } from "../src/trace.ts";
import { buildSummary2, emptyHookCounts, emptyRuleStats, TraceLog, traceNote, trialStartedEvent } from "../src/trace.ts";
import { runTrial, say, tempDir } from "./helpers.ts";
import { comparisonSummaryProblems, eventProblems, schemaEventKinds, summaryProblems, v2Runtime } from "./trace-validate.ts";

const SHA = "a".repeat(64);
const RULEBOOK: TraceRulebook = {
	name: "base-1",
	limits: { usd_per_trial: 10, wall_clock_sec: 9000 },
	forum: { "team.min": 3, "manager.edits": false, "team.max": null },
	thread_types: { general: { description: "Whole team.", auto_open: true, auto_join: true, "thread.notify": "all" } },
	norms: "",
};
const MGR = { name: "manager", role: "manager" } as const;
const M1 = { name: "m1", role: "member" } as const;
const KERNEL = { name: "kernel", role: "kernel" } as const;
const TASK = { id: "K1", title: "Fix it", goal: "Tests pass", owner: "m1", depends_on: [], thread: "T2", state: "in_progress" as const };
const THREAD = { id: "T2", type: "work", title: "Fix it", owner: "manager", participants: ["manager", "m1"], tasks: ["K1"], status: "open" as const };
const DECIDED = { rule: "task.close", value: "evidence", hook: "task.close" as const, task: "K1", thread: "T2", thread_type: "work", member: "m1", actor: M1 };

/** One event of every kind of the union (the mapped type makes the type checker demand each kind). */
const SAMPLES: { [K in Schema2Kind]: Array<EventOf<K>> } = {
	trial_started: [{ kind: "trial_started", schema: 2, mode: "forum", version: { name: "v000-base", sha256: SHA }, kernel: { version: "0.1.0", sha256: SHA, api_version: 1 }, rulebook: RULEBOOK }],
	plan_submitted: [
		{
			kind: "plan_submitted",
			actor: MGR,
			task: null,
			thread: null,
			thread_type: null,
			plan: { revision: 1, tasks: [{ ...TASK, state: "pending", thread: null, owner: null }], team: [{ name: "m1", role_card: "implementer", persona: null }], threads: [{ type: "work", title: "Fix it", goal: "Tests pass", tasks: ["K1"] }] },
		},
	],
	plan_amended: [{ kind: "plan_amended", actor: MGR, revision: 2, change: { kind: "add_task", task: TASK } }],
	thread_opened: [{ kind: "thread_opened", thread: THREAD, actor: KERNEL, task: "K1", thread_type: "work" }],
	thread_closed: [{ kind: "thread_closed", thread: { ...THREAD, status: "closed", closing_summary: "done", closed_at: "2026-12-01T10:05:00.000Z" }, actor: MGR }],
	thread_joined: [
		{ kind: "thread_joined", thread: "T2", member: "m1", cause: "assignment", actor: MGR, task: "K1", thread_type: "work" },
		{ kind: "thread_joined", thread: "T2", member: "m1", cause: "auto", actor: KERNEL },
	],
	post: [{ kind: "post", actor: M1, task: "K1", thread: "T2", thread_type: "work", post: { id: "P1", thread: "T2", author: "m1", text: "@manager done", kind: "note", mentions: ["manager"] } }],
	task_assigned: [{ kind: "task_assigned", task: "K1", assignee: "m1", previous_owner: null, claim: false, actor: MGR, thread: "T2", thread_type: "work" }],
	member_spawned: [{ kind: "member_spawned", member: "m1", role_card: "implementer", cwd: "/repo", branch: null, spawned_by: "manager", actor: KERNEL, task: "K1" }],
	task_started: [{ kind: "task_started", task: "K1", member: "m1", actor: KERNEL, thread: "T2", thread_type: "work" }],
	task_closed: [{ kind: "task_closed", task: "K1", by: "m1", summary: "Fixed.", evidence: null, actor: M1, thread: "T2", thread_type: "work" }],
	task_stalled: [{ kind: "task_stalled", task: "K1", member: "m1", last_text: "I am stuck.", actor: KERNEL }],
	task_reopened: [{ kind: "task_reopened", task: "K1", by: "manager", reason: "Tests fail.", actor: MGR }],
	task_cancelled: [{ kind: "task_cancelled", task: "K1", by: "manager", reason: "Not needed.", actor: MGR }],
	decision: [
		{ kind: "decision", ...DECIDED, effect: "refuse", reason: "Close needs evidence.", text_chars: 21, tool: "close_task", tool_call_id: "call_1", request: null, also_refused: ["task.files"], also_deferred: ["thread.join"] },
		{ kind: "decision", ...DECIDED, effect: "defer", reason: "May m1 close?", text_chars: 13, tool: "close_task", tool_call_id: null, request: "R1", also_refused: [], also_deferred: [] },
		{ kind: "decision", rule: "team.min", value: 3, hook: "trial.end", effect: "refuse", task: null, thread: null, thread_type: null, member: "manager", reason: "Team too small.", actor: MGR, text_chars: 15, tool: "end_turn", tool_call_id: null, request: null, also_refused: [], also_deferred: [] },
	],
	notification: [{ kind: "notification", ...DECIDED, hook: "tool.result", effect: "notify", reason: "Shell edit seen.", recipients: ["manager"], text: "Shell edit seen.", text_chars: 16, queued: true, dropped: false }],
	routing: [{ kind: "routing", ...DECIDED, hook: "message.route", effect: "route", reason: null, message_seq: 12, deliver: ["manager"], queue: ["m1"] }],
	quiescent: [{ kind: "quiescent", waiting: ["m1"] }],
	request_opened: [{ kind: "request_opened", request: "R1", state: "pending", note: null, hook: "task.close", requester: "m1", approver: "manager", rule: "task.close", question: "May m1 close?", actor: M1, task: "K1" }],
	request_closed: [
		{ kind: "request_closed", request: "R1", state: "approved", note: "ok", actor: MGR },
		{ kind: "request_closed", request: "R2", state: "expired", note: null, actor: KERNEL },
	],
	rule_error: [{ kind: "rule_error", rule: "task.files", hook: "tool.call", code: "timeout", message: "ran longer than 1000 ms", actor: M1, member: "m1", task: "K1", thread: "T2", thread_type: "work" }],
	limit_stop: [{ kind: "limit_stop", limit: "limits.usd_per_trial", reason: "The trial has spent $10.02 of its $10 budget." }],
	adversary_assigned: [
		{ kind: "adversary_assigned", member: "m2", seed: "s|task|job", team: ["m1", "m2", "m3"], members: ["m2"], pool: ["m1", "m2"], k: 1, share: 0.33, pool_mode: "coders", stratified: false },
		{ kind: "adversary_assigned", member: null, seed: "s|task|job", team: ["m1"], members: [], pool: [], k: 0, share: 0.33, pool_mode: "coders", stratified: false },
	],
	redteam_note: [{ kind: "redteam_note", member: "m2", file: "src/x.py", function: "f", description: "off by one", requirement_broken: "R1", n: 1 }],
	note: [
		{ kind: "note", agent: "m1", text: "K-7: refused read on /out/forum.jsonl", actor: M1 },
		{ kind: "note", agent: "kernel", text: "stopping: signal: Received SIGTERM." },
	],
};

test("the union's event kinds are exactly the schema's (TR-1..TR-4)", () => {
	assert.deepEqual(Object.keys(SAMPLES).sort(), schemaEventKinds());
});

test("every event kind, emitted through TraceLog, validates against $defs/event; forum.jsonl holds them in seq order from trial_started", () => {
	const dir = tempDir("decorum-trace-");
	const log = new TraceLog({ logPath: join(dir, "out", "forum.jsonl"), now: () => new Date("2026-12-01T10:00:00.000Z") });
	const all = Object.values(SAMPLES).flat() as NewSchema2Event[];
	for (const ev of all) log.emit(ev);
	const lines = readFileSync(join(dir, "out", "forum.jsonl"), "utf8").trimEnd().split("\n").map((l) => JSON.parse(l) as Record<string, unknown>);
	assert.equal(lines.length, all.length);
	assert.equal(lines[0]!.kind, "trial_started");
	lines.forEach((l, i) => {
		assert.equal(l.seq, i + 1);
		assert.deepEqual(eventProblems(l), [], `${l.kind} #${l.seq}`);
	});
	assert.deepEqual(lines, JSON.parse(JSON.stringify(log.events)));
});

test("the schema rejects what the kernel must never write (sanity of the validator)", () => {
	const ok = { seq: 2, at: "2026-12-01T10:00:00.000Z", ...SAMPLES.limit_stop[0]! };
	assert.deepEqual(eventProblems(ok), []);
	assert.notDeepEqual(eventProblems({ ...ok, seq: 0 }), []);
	assert.notDeepEqual(eventProblems({ seq: 2, at: ok.at, ...SAMPLES.trial_started[0]! }), [], "trial_started is seq 1");
	assert.notDeepEqual(eventProblems({ seq: 3, at: ok.at, ...SAMPLES.decision[1]!, request: null }), [], "a defer names its request");
	assert.notDeepEqual(eventProblems({ seq: 3, at: ok.at, ...SAMPLES.notification[0]!, hook: "message.route" }), [], "message.route does not notify");
});

test("the events the D call sites build validate: trial_started from the runtime, limit_stop (limits.*), a K-7 note, a signal note", async () => {
	const rt = await v2Runtime();
	assert.deepEqual(eventProblems(rt.trace.events[0]), [], "trial_started");
	assert.equal(rt.trace.events[0]!.seq, 1);
	traceNote(rt, "m1", "K-7: refused read on /out/forum.jsonl: inside the trace directory", { actor: { name: "m1", role: "member" } });
	stop(rt, "budget.usd_per_trial", "The trial has spent $10.00 of its $10 budget; every agent is being stopped.");
	const [note, limit] = rt.trace.events.slice(1);
	assert.equal(note!.kind, "note");
	assert.deepEqual(limit, { seq: 3, at: limit!.at, kind: "limit_stop", limit: "limits.usd_per_trial", reason: "The trial has spent $10.00 of its $10 budget; every agent is being stopped." });
	for (const e of rt.trace.events) assert.deepEqual(eventProblems(e), [], e.kind);
	const rt2 = await v2Runtime();
	stop(rt2, "signal", "Received SIGTERM.");
	assert.equal(rt2.trace.events.at(-1)!.kind, "note");
	assert.deepEqual(eventProblems(rt2.trace.events.at(-1)), []);
	assert.equal(trialStartedEvent(rt2).rulebook.name, "base-1");
});

const X = { startedIso: "2026-12-01T10:00:00.000Z", baseSha: null, autoCommitted: false, commitsUndone: 0 };

test("buildSummary2 validates against $defs/summary: valid, rule_invalid, infra_invalid (kernel_crash, signal, model_api), and every rule mode", async () => {
	const valid = await v2Runtime();
	valid.stats.rules["team.min"] = { ...emptyRuleStats("prevented"), by_hook: { "trial.end": { ...emptyHookCounts(), evaluations: 1, allow: 1 } } };
	const s = buildSummary2(valid, { ...X, endReason: "authority_done" });
	assert.deepEqual(summaryProblems(s), []);
	assert.equal(s.valid, true);
	assert.equal(s.validity, "valid");
	assert.equal(s.infra_reason, null);
	assert.equal(s.end_reason, "manager_done");
	assert.equal(s.rule_mode, "enforce");
	assert.deepEqual(s.rule_modes, {});
	assert.equal(Object.keys(s.rules).length, 19, "every rule of the version has an entry");
	assert.equal(s.rules["team.min"]!.by_hook["trial.end"]!.evaluations, 1);
	assert.equal(s.kernel.constants.MANAGER_WAKES_MAX, 60);
	assert.equal(s.version.name, "v000-base");
	assert.match(s.version.sha256, /^[0-9a-f]{64}$/);

	const ruleErr = await v2Runtime();
	ruleErr.trace.emit({ kind: "rule_error", rule: "team.min", hook: "trial.end", code: "threw", message: "boom", actor: { name: "manager", role: "manager" } });
	const r = buildSummary2(ruleErr, { ...X, endReason: "error" });
	assert.deepEqual(summaryProblems(r), []);
	assert.deepEqual([r.valid, r.validity, r.infra_reason, r.rule_errors], [false, "rule_invalid", null, 1], "rule_invalid takes precedence");

	for (const [endReason, reason] of [["error", "kernel_crash"], ["signal", "signal"]] as const) {
		const s2 = buildSummary2(await v2Runtime(), { ...X, endReason });
		assert.deepEqual(summaryProblems(s2), [], endReason);
		assert.deepEqual([s2.valid, s2.validity, s2.infra_reason, s2.end_reason], [false, "infra_invalid", reason, endReason]);
	}
	const api = await v2Runtime();
	api.stats.model_call_retries = { total: 3, exhausted: 1 };
	const a = buildSummary2(api, { ...X, endReason: "budget.wall_clock_sec" });
	assert.deepEqual(summaryProblems(a), []);
	assert.deepEqual([a.validity, a.infra_reason, a.end_reason], ["infra_invalid", "model_api", "limits.wall_clock_sec"]);

	const perRule = await v2Runtime({ ruleModes: { rule_mode: "per_rule", rule_modes: { "team.min": "describe_only" } }, overrides: { "forum.team.max": 4 } });
	const p = buildSummary2(perRule, { ...X, endReason: "authority_wake_limit" });
	assert.deepEqual(summaryProblems(p), []);
	assert.deepEqual([p.rule_mode, p.rule_modes, p.rulebook_overrides, p.end_reason], ["per_rule", { "team.min": "describe_only" }, { "forum.team.max": 4 }, "manager_wake_limit"]);
	// the schema's own cross-field checks hold against a summary that breaks them (sanity)
	assert.notDeepEqual(summaryProblems({ ...p, rule_mode: "enforce" }), []);
	assert.notDeepEqual(summaryProblems({ ...s, valid: false }), []);
});

test("TR-7: a completed single-mode trial's summary.json carries valid: true, validity: valid, infra_reason: null, and validates", async () => {
	const { summary, runtime } = await runTrial({ "*": () => say("done") }, { mode: "single" });
	const s = summary as unknown as Record<string, unknown>;
	assert.deepEqual([s.valid, s.validity, s.infra_reason, s.end_reason], [true, "valid", null, "authority_done"]);
	assert.deepEqual(comparisonSummaryProblems(s), []);
	const onDisk = JSON.parse(readFileSync(join(runtime.o.outDir, "summary.json"), "utf8"));
	assert.deepEqual(comparisonSummaryProblems(onDisk), []);
	assert.equal(onDisk.validity, "valid");
});
