// Stream D (M4): the schema 2 trace log, the fold of forum.jsonl and summary.json schema 2 (TR-1, TR-5; Q-M4-20),
// end reasons and validity (D-5, TR-5, TR-7; Q-M4-23), K-7 (Q-M4-8), shell-edit detection and edit counts (H-18,
// W4.23), the tool.result / usage.update raises, model-call retries (B-6), and each agent's system-prompt hash.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";
import { test } from "node:test";
import type { AgentHandle } from "../src/agents.ts";
import { changedPaths, createAgent, gitDirtySnapshot, K7_REFUSAL, outputHead, protectedDirs, realpathLoose, traceDirTarget } from "../src/agents.ts";
import { PI_AGENT_DIR } from "../src/constants.ts";
import { checkBudget, limitsOf } from "../src/limits.ts";
import type { MemberRecord } from "../src/member_loop.ts";
import { singleTrial } from "../src/modes/single.ts";
import type { Schema2Event } from "../src/trace.ts";
import { buildLegacySummary, buildSummary2, emptyHookCounts, emptyRuleStats, foldDiffs, foldTrace, forumEndReason, limitName, promptSha256, TraceLog, traceV2, trialStartedEvent, validityOf } from "../src/trace.ts";
import type { ForumRuntime } from "../src/trial.ts";
import { fauxAssistantMessage, fauxToolCall } from "@earendil-works/pi-ai";
import { call, gitRepo, runTrial, say, tempDir } from "./helpers.ts";
import { comparisonSummaryProblems, summaryProblems, v2Runtime } from "./trace-validate.ts";

// ---------------------------------------------------------------- TraceLog

test("TraceLog: seq from 1 with trial_started first and only once, at from the clock, one JSON line per event, subscribers told", () => {
	const dir = tempDir("decorum-trace-");
	let t = Date.parse("2026-12-01T10:00:00.000Z");
	const log = new TraceLog({ logPath: join(dir, "forum.jsonl"), now: () => new Date(t) });
	assert.equal(log.started, false);
	assert.throws(() => log.emit({ kind: "quiescent", waiting: [] }), /first event must be trial_started/);
	const seen: Schema2Event[] = [];
	const off = log.subscribe((e) => seen.push(e));
	const first = log.emit({ kind: "trial_started", schema: 2, mode: "forum", version: { name: "v", sha256: "0".repeat(64) }, kernel: { version: "0.1.0", sha256: "0".repeat(64), api_version: 1 }, rulebook: { name: "r", limits: { usd_per_trial: null, wall_clock_sec: null }, forum: {}, thread_types: {}, norms: "" } });
	assert.equal(first.seq, 1);
	assert.equal(log.started, true);
	t += 1500;
	const q = log.emit({ kind: "quiescent", waiting: ["m1"] });
	assert.deepEqual(Object.keys(q).slice(0, 3), ["seq", "at", "kind"]);
	assert.deepEqual([q.seq, q.at], [2, "2026-12-01T10:00:01.500Z"]);
	assert.throws(() => log.emit({ kind: "trial_started", schema: 2, mode: "forum", version: first.version, kernel: first.kernel, rulebook: first.rulebook }), /once/);
	off();
	log.emit({ kind: "note", agent: "kernel", text: "x" });
	assert.equal(seen.length, 2);
	const lines = readFileSync(join(dir, "forum.jsonl"), "utf8").trimEnd().split("\n");
	assert.deepEqual(lines.map((l) => JSON.parse(l).seq), [1, 2, 3]);
	assert.equal(new TraceLog().emit(first).seq, 1, "no logPath: in memory only");
});

// ---------------------------------------------------------------- end reasons, validity

test("D-5 end reasons: authority_* and budget.* become manager_* and limits.*; unknown is error", () => {
	assert.equal(forumEndReason("authority_done"), "manager_done");
	assert.equal(forumEndReason("manager_done"), "manager_done");
	assert.equal(forumEndReason("authority_wake_limit"), "manager_wake_limit");
	assert.equal(forumEndReason("budget.usd_per_trial"), "limits.usd_per_trial");
	assert.equal(forumEndReason("budget.wall_clock_sec"), "limits.wall_clock_sec");
	assert.equal(forumEndReason("limits.wall_clock_sec"), "limits.wall_clock_sec");
	assert.equal(forumEndReason("signal"), "signal");
	assert.equal(forumEndReason("error"), "error");
	assert.equal(forumEndReason("something new"), "error");
	assert.equal(limitName("budget.usd_per_trial"), "limits.usd_per_trial");
	assert.equal(limitName("signal"), "signal");
});

test("validity (TR-5, TR-7): rule errors first, then signal, exhausted retries (K-2: before error), error; valid only when none", () => {
	const v = (ruleErrors: number, endReason: string, retriesExhausted = 0) => validityOf({ ruleErrors, endReason, retriesExhausted });
	assert.deepEqual(v(0, "manager_done"), { valid: true, validity: "valid", infra_reason: null });
	assert.deepEqual(v(0, "limits.usd_per_trial"), { valid: true, validity: "valid", infra_reason: null });
	assert.deepEqual(v(2, "error", 1), { valid: false, validity: "rule_invalid", infra_reason: null });
	assert.deepEqual(v(0, "error"), { valid: false, validity: "infra_invalid", infra_reason: "kernel_crash" });
	assert.deepEqual(v(0, "signal"), { valid: false, validity: "infra_invalid", infra_reason: "signal" });
	assert.deepEqual(v(0, "authority_done", 1), { valid: false, validity: "infra_invalid", infra_reason: "model_api" });
	// K-2: a model call that never answered ends the trial on `error` with one exhausted call: model_api, not kernel_crash
	assert.deepEqual(v(0, "error", 1), { valid: false, validity: "infra_invalid", infra_reason: "model_api" });
	assert.deepEqual(v(0, "signal", 1), { valid: false, validity: "infra_invalid", infra_reason: "signal" });
});

test("TR-7 in the comparison modes: a crash is infra_invalid kernel_crash, exhausted retries model_api, never rule_invalid; nothing else added", async () => {
	const { summary, runtime } = await runTrial({ "*": () => say("done") }, { mode: "single" });
	const keys = Object.keys(summary);
	assert.deepEqual(keys.slice(0, 5), ["decorum_version", "mode", "valid", "validity", "infra_reason"]);
	const x = { startedIso: new Date().toISOString(), baseSha: null, autoCommitted: false, commitsUndone: 0 };
	const crashed = buildLegacySummary(runtime, { ...x, endReason: "error" });
	assert.deepEqual([crashed.valid, crashed.validity, crashed.infra_reason], [false, "infra_invalid", "kernel_crash"]);
	assert.deepEqual(comparisonSummaryProblems(crashed), []);
	runtime.stats.model_call_retries.exhausted = 1;
	const api = buildLegacySummary(runtime, { ...x, endReason: "authority_done" });
	assert.deepEqual([api.valid, api.validity, api.infra_reason], [false, "infra_invalid", "model_api"]);
	assert.deepEqual(comparisonSummaryProblems(api), []);
	assert.equal(Object.keys(api).length, keys.length, "only the three TR-7 fields were added");
});

test("modes/single.ts singleTrial runs the one agent once and ends authority_done", async () => {
	const { runtime: rt2 } = await runTrial({ "*": () => say("done") }, { mode: "single" });
	rt2.agents.clear();
	assert.equal(await singleTrial(rt2), "authority_done");
	assert.equal([...rt2.agents.keys()].join(), "authority");
	assert.equal(rt2.agents.get("authority")!.usage.llmCalls, 1);
});

// ---------------------------------------------------------------- the fold (TR-5, Q-M4-20)

const MGR = { name: "manager", role: "manager" } as const;
const M1 = { name: "m1", role: "member" } as const;

/** A trace with two refusing rules on one action, a defer that lost, a defer, notifications (one dropped), a routing, rule errors and requests. */
function emitDecisions(rt: ForumRuntime): void {
	const base = { task: "K1", thread: "T2", thread_type: "work", member: "m1", actor: M1 };
	rt.trace.emit({ kind: "decision", rule: "task.close", value: "evidence", hook: "task.close", effect: "refuse", ...base, reason: "Evidence needed.", text_chars: 16, tool: "close_task", tool_call_id: "c1", request: null, also_refused: ["task.files"], also_deferred: ["thread.join"] });
	rt.trace.emit({ kind: "decision", rule: "plan.amend", value: "propose", hook: "plan.amend", effect: "defer", ...base, reason: "May I add K2?", text_chars: 13, tool: "propose_task", tool_call_id: "c2", request: "R1", also_refused: [], also_deferred: [] });
	rt.trace.emit({ kind: "request_opened", request: "R1", state: "pending", note: null, actor: M1 });
	rt.trace.emit({ kind: "request_closed", request: "R1", state: "approved", note: null, actor: MGR });
	rt.trace.emit({ kind: "request_opened", request: "R2", state: "pending", note: null, actor: M1 });
	rt.trace.emit({ kind: "request_closed", request: "R2", state: "expired", note: null, actor: { name: "kernel", role: "kernel" } });
	rt.trace.emit({ kind: "notification", rule: "thread.notify", value: "mentions", hook: "thread.post", effect: "notify", ...base, member: "manager", actor: MGR, reason: "Read T2.", recipients: ["m1", "manager"], text: "Read T2.", text_chars: 8, queued: false, dropped: false });
	rt.trace.emit({ kind: "notification", rule: "thread.notify", value: "mentions", hook: "thread.post", effect: "notify", ...base, member: "manager", actor: MGR, reason: "Read T2.", recipients: ["m1"], text: "Read T2.", text_chars: 8, queued: false, dropped: true });
	rt.trace.emit({ kind: "routing", rule: "thread.notify", value: "digest", hook: "message.route", effect: "route", ...base, reason: null, message_seq: 3, deliver: [], queue: ["m1"] });
	rt.trace.emit({ kind: "rule_error", rule: "task.files", hook: "tool.call", code: "threw", message: "x", actor: M1 });
	rt.trace.emit({ kind: "decision", rule: "team.min", value: 3, hook: "trial.end", effect: "refuse", task: null, thread: null, thread_type: null, member: "manager", actor: MGR, reason: "Spawn 3.", text_chars: 8, tool: "end_turn", tool_call_id: null, request: null, also_refused: [], also_deferred: [] });
}

/** The per-handler counts stream B's bus keeps for that trace (evaluations and allow have no events). */
function statsFor(rt: ForumRuntime): void {
	const h = (o: Partial<ReturnType<typeof emptyHookCounts>>) => ({ ...emptyHookCounts(), ...o });
	rt.stats.rules = {
		"task.close": { ...emptyRuleStats("prevented"), chars: 16, by_hook: { "task.close": h({ evaluations: 4, refuse: 1, allow: 3 }) } },
		"task.files": { ...emptyRuleStats("prevented"), errors: 1, by_hook: { "task.close": h({ evaluations: 1, refuse: 1 }), "tool.call": h({ evaluations: 9, allow: 9, errors: 1 }) } },
		"thread.join": { ...emptyRuleStats("prevented"), by_hook: { "task.close": h({ evaluations: 1, defer: 1 }) } },
		"plan.amend": { ...emptyRuleStats("prevented"), chars: 13, by_hook: { "plan.amend": h({ evaluations: 1, defer: 1 }) } },
		"thread.notify": { ...emptyRuleStats("prevented"), chars: 16, by_hook: { "thread.post": h({ evaluations: 2, allow: 2, notify: 2 }), "message.route": h({ evaluations: 5, route: 1, allow: 4 }) } },
		"team.min": { ...emptyRuleStats("prevented"), chars: 8, probe_evaluations: 3, by_hook: { "trial.end": h({ evaluations: 1, refuse: 1 }) } },
	};
}

function member(name: string): MemberRecord {
	return { name, role_card: "implementer", persona: null, state: "idle", tasks: ["K1"], current_task: null, tasks_done: ["K1"], files_touched: [], spawned_by: "manager", spawned_at: null, last_active_at: null, idle_turns: 0, cwd: null, branch: null, system_prompt_sha256: null, rule_text_chars: 0 };
}

test("fold: a decision counts its rule once and each also_refused / also_deferred rule once more; notifications (dropped included), routings, rule errors, requests, rule_text_chars", async () => {
	const rt = await v2Runtime();
	emitDecisions(rt);
	const f = foldTrace(rt.trace.events);
	assert.deepEqual(f.rules["task.close"]!.by_hook["task.close"], { ...emptyHookCounts(), refuse: 1 });
	assert.deepEqual(f.rules["task.files"]!.by_hook["task.close"], { ...emptyHookCounts(), refuse: 1 });
	assert.equal(f.rules["task.files"]!.chars, 0, "an also_refused rule shows chars 0");
	assert.deepEqual(f.rules["thread.join"]!.by_hook["task.close"], { ...emptyHookCounts(), defer: 1 });
	assert.equal(f.rules["thread.notify"]!.by_hook["thread.post"]!.notify, 2);
	assert.equal(f.rules["thread.notify"]!.by_hook["message.route"]!.route, 1);
	assert.equal(f.rules["thread.notify"]!.chars, 16);
	assert.deepEqual([f.decisions, f.notifications, f.routings, f.rule_errors, f.notifications_dropped], [3, 2, 1, 1, 1]);
	assert.deepEqual(f.requests, { opened: 2, approved: 1, rejected: 0, expired: 1, approved_then_refused: 0 });
	// resolution 5: decisions on m1's actions (16 + 13) and notifications to m1 (8 + 8); the manager: 8 + 8
	assert.deepEqual(f.rule_text_chars, { m1: 45, manager: 16 });
});

test("buildSummary2's counts equal the fold of forum.jsonl (TR-5): by_hook per handler return, totals, members' rule_text_chars; a broken count is caught", async () => {
	const rt = await v2Runtime();
	emitDecisions(rt);
	statsFor(rt);
	rt.members.set("m1", member("m1"));
	const s = buildSummary2(rt, { startedIso: "2026-12-01T10:00:00.000Z", baseSha: null, endReason: "authority_done", autoCommitted: false, commitsUndone: 0 });
	assert.deepEqual(summaryProblems(s), []);
	assert.deepEqual(foldDiffs(s, rt.trace.events), []);
	assert.equal(s.rules["team.min"]!.probe_evaluations, 3);
	assert.deepEqual([s.rule_errors, s.notifications_dropped, s.validity], [1, 1, "rule_invalid"]);
	assert.deepEqual(s.requests, { opened: 2, approved: 1, rejected: 0, expired: 1, approved_then_refused: 0 });
	assert.equal(s.members[0]!.rule_text_chars, 45);
	// written to disk and read back, it is the same
	const onDisk = JSON.parse(JSON.stringify(s));
	assert.deepEqual(foldDiffs(onDisk, rt.trace.events.map((e) => JSON.parse(JSON.stringify(e)))), []);
	// a summary whose counts drift from the trace fails the fold
	rt.stats.rules["task.files"]!.by_hook["task.close"]!.refuse = 0;
	const bad = buildSummary2(rt, { startedIso: "2026-12-01T10:00:00.000Z", baseSha: null, endReason: "authority_done", autoCommitted: false, commitsUndone: 0 });
	assert.deepEqual(foldDiffs(bad, rt.trace.events), ["rules.task.files.by_hook.task.close.refuse: summary 0, fold 1"]);
});

test("summary.json schema 2 keys: renames (models.manager*, manager_wakes), kernel constants, plan, edits, retries, the git outcome", async () => {
	const rt = await v2Runtime();
	rt.authorityWakes = 2;
	rt.stats.edits.by_tool.bash = 1;
	const s = buildSummary2(rt, { startedIso: "2026-12-01T10:00:00.000Z", baseSha: "abc", endReason: "budget.usd_per_trial", autoCommitted: true, commitsUndone: 0 });
	assert.deepEqual(Object.keys(s.models), ["manager", "member", "manager_thinking", "member_thinking"]);
	assert.equal(s.manager_wakes, 2);
	assert.equal(s.end_reason, "limits.usd_per_trial");
	assert.deepEqual(s.plan, { revision: 0, tasks: [] });
	assert.deepEqual(s.edits, { by_tool: { write: 0, edit: 0, bash: 1 } });
	assert.deepEqual(s.model_call_retries, { total: 0, exhausted: 0 });
	for (const k of ["MANAGER_WAKES_MAX", "WAIT_MIN_SEC", "WAIT_MAX_SEC", "WAIT_DEFAULT_SEC", "TICK_SEC", "NOTIFY_MIN_GAP_SEC", "NOTIFY_MAX_PER_TRIAL", "RULE_TEXT_MAX_CHARS", "DESCRIBE_MAX_CHARS", "TYPE_DESCRIPTION_MAX_CHARS"])
		assert.equal(typeof s.kernel.constants[k], "number", k);
	assert.equal(s.base_sha, "abc");
	assert.equal(s.auto_committed, true);
	assert.equal(s.rulebook.name, "base-1");
	assert.deepEqual(s.rulebook.limits, trialStartedEvent(rt).rulebook.limits);
});

test("limits: forum v2 reads the version's limits, the wall clock the tighter of the rulebook's and the launcher's", async () => {
	const rt = await v2Runtime();
	assert.deepEqual(limitsOf(rt).limits, { usd_per_trial: 10, wall_clock_sec: 9000 });
	(rt.o as { wallClockSec?: number }).wallClockSec = 600;
	assert.deepEqual(limitsOf(rt).limits, { usd_per_trial: 10, wall_clock_sec: 600 });
	const s = { costUsd: 10.5, startedAtMs: 0, nowMs: 0, liveWorkers: 0, totalWorkers: 0 };
	const d = checkBudget(limitsOf(rt), s);
	assert.equal(d.ok, false);
	assert.equal(!d.ok && d.rule, "budget.usd_per_trial", "the decision keeps the kernel's name; the trace renames it (limit_stop)");
});

// ---------------------------------------------------------------- K-7 (Q-M4-8)

test("K-7: read, grep, find and ls on --out and <workDir>/pi-agent are refused, through .., a symlink and ~-free relative paths; the repo and <workDir>/worktrees are not", () => {
	const repo = gitRepo();
	const out = tempDir("decorum-out-");
	const work = tempDir("decorum-work-");
	mkdirSync(join(work, "worktrees", "m1"), { recursive: true });
	writeFileSync(join(out, "forum.jsonl"), "{}\n");
	symlinkSync(out, join(repo, "trace-link"));
	const dirs = protectedDirs({ o: { outDir: out, workDir: work } } as unknown as ForumRuntime);
	const hit = (tool: string, path: string | undefined, cwd = repo) => traceDirTarget(tool, path === undefined ? {} : { path }, cwd, dirs);
	for (const tool of ["read", "grep", "find", "ls"]) {
		assert.ok(hit(tool, join(out, "forum.jsonl")), `${tool} absolute`);
		assert.ok(hit(tool, join(repo, "..", basename(out), "forum.jsonl")), `${tool} through ..`);
		assert.ok(hit(tool, "trace-link/forum.jsonl"), `${tool} through a symlink`);
		assert.ok(hit(tool, "trace-link"), `${tool} the symlink itself`);
		assert.ok(hit(tool, `@${out}`), `${tool} with pi's @ prefix`);
		assert.ok(hit(tool, join(work, PI_AGENT_DIR, "auth.json")), `${tool} pi's agent dir (not yet created)`);
		assert.equal(hit(tool, "README.md"), null, `${tool} the repository`);
		assert.equal(hit(tool, join(work, "worktrees", "m1")), null, `${tool} a member's worktree`);
		assert.equal(hit(tool, ".", join(work, "worktrees", "m1")), null, `${tool} inside its own worktree`);
	}
	assert.ok(hit("ls", undefined, out), "no path: the cwd");
	assert.equal(hit("ls", undefined), null);
	assert.equal(hit("bash", out), null, "bash is not covered (documented limitation)");
	assert.equal(hit("write", join(out, "x")), null, "only the read-side tools");
	assert.equal(realpathLoose(join(repo, "trace-link", "nope", "deeper")), join(realpathLoose(out), "nope", "deeper"));
});

test("K-7 in a forum trial: the refused calls get the kernel's refusal and leave a note (not a decision); ordinary reads work", async () => {
	let rt: ForumRuntime | undefined;
	const steps = (t: { step: number }) => {
		const out = rt!.o.outDir;
		switch (t.step) {
			case 0:
				return call("read", { path: join(out, "forum.jsonl") });
			case 1:
				return call("ls", { path: join(rt!.o.repo, "..", basename(out)) });
			case 2:
				return call("read", { path: "trace-link/forum.jsonl" });
			case 3:
				return call("grep", { pattern: "x", path: join(rt!.o.workDir, PI_AGENT_DIR) });
			case 4:
				return call("read", { path: "README.md" });
			default:
				return say("done");
		}
	};
	let seen = "";
	await runTrial(
		{ manager: (t) => ((seen = t.seen), steps(t)) },
		{
			// base-1 (v000-base): the manager reads and ends; no team is required
			set: { "forum.team.min": 0 },
			onRuntime: (r) => {
				rt = r;
				symlinkSync(r.o.outDir, join(r.o.repo, "trace-link"));
			},
		},
	);
	assert.equal(seen.split(K7_REFUSAL).length - 1, 4, "four refusals");
	assert.match(seen, /\bbase\b/, "README.md was read");
	const events = readFileSync(join(rt!.o.outDir, "forum.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l)) as Array<{ kind: string; text?: string; rule?: string }>;
	assert.equal(events.filter((e) => e.kind === "note" && e.text?.startsWith("K-7: refused")).length, 4);
	assert.equal(events.filter((e) => e.kind === "refusal" || e.kind === "decision").length, 0, "no decision row");
});

// ---------------------------------------------------------------- shell edits (H-18), edits.by_tool, tool.result, usage.update

test("shell-edit detection: a snapshot diff finds new, changed, re-changed and deleted files, and nothing when nothing changed", async () => {
	const repo = gitRepo({ "a.txt": "a\n", "b.txt": "b\n", "c.txt": "c\n" });
	writeFileSync(join(repo, "b.txt"), "b changed\n");
	const before = (await gitDirtySnapshot(repo))!;
	assert.deepEqual([...before.keys()], ["b.txt"]);
	assert.deepEqual(changedPaths(before, (await gitDirtySnapshot(repo))!), []);
	writeFileSync(join(repo, "a.txt"), "a changed\n");
	writeFileSync(join(repo, "b.txt"), "b changed again, longer\n");
	execFileSync("rm", [join(repo, "c.txt")]);
	mkdirSync(join(repo, "sub"));
	writeFileSync(join(repo, "sub", "new.txt"), "n\n");
	assert.deepEqual(changedPaths(before, (await gitDirtySnapshot(repo))!), ["a.txt", "b.txt", "c.txt", "sub/new.txt"]);
	// same size, new mtime: still seen
	const s2 = (await gitDirtySnapshot(repo))!;
	writeFileSync(join(repo, "a.txt"), "A changed\n");
	utimesSync(join(repo, "a.txt"), new Date(Date.now() + 5000), new Date(Date.now() + 5000));
	assert.deepEqual(changedPaths(s2, (await gitDirtySnapshot(repo))!), ["a.txt"]);
	assert.equal(await gitDirtySnapshot(tempDir()), null, "not a checkout");
	assert.equal(outputHead({ content: [{ type: "text", text: "x".repeat(3000) }] }).length, 2000);
});

test("schema 2 forum trial: tool.result carries a bash call's changed files and edits.by_tool counts write, edit and shell edits; usage.update carries each response's cost", async () => {
	// base-1 (v000-base) with manager.edits: true, so the manager may write; forum mode writes schema 2
	const raised: Array<{ hook: string; fields: Record<string, unknown> }> = [];
	let rt: ForumRuntime | undefined;
	const steps = [
		call("bash", { command: "echo hi > shell.txt && echo more >> README.md" }),
		call("write", { path: "w.txt", content: "one\n" }),
		call("edit", { path: "w.txt", edits: [{ oldText: "one", newText: "two" }] }),
		call("bash", { command: "ls" }),
		// two bash calls in one message run in parallel in the same checkout: neither's paths are exact
		fauxAssistantMessage([fauxToolCall("bash", { command: "echo a > p1.txt" }), fauxToolCall("bash", { command: "echo b > p2.txt" })], { stopReason: "toolUse" }),
		call("read", { path: "README.md" }),
	];
	const before = [0, 1, 2, 3, 4, 6, 7];
	// each step waits for the previous call's tool.result (a bash call's comes after its second git status)
	const resultsRaised = () => raised.filter((r) => r.hook === "tool.result").length;
	const settle = async (n: number) => {
		for (let i = 0; i < 400 && resultsRaised() < n; i++) await new Promise((r) => setTimeout(r, 5));
	};
	await runTrial(
		{ manager: async (t) => (await settle(before[t.step] ?? 7), steps[t.step] ?? say("done")) },
		{
			set: { "forum.manager.edits": true, "forum.team.min": 0 },
			onRuntime: (r) => {
				rt = r;
				const orig = r.raise.bind(r);
				(r as unknown as { raise: (h: string, f: Record<string, unknown>, a: unknown) => unknown }).raise = (hook, fields, at) => {
					if (hook === "tool.result" || hook === "usage.update") {
						raised.push({ hook, fields });
						return undefined;
					}
					return (orig as unknown as (h: string, f: unknown, a: unknown) => unknown)(hook, fields, at);
				};
			},
		},
	);
	assert.ok(traceV2(rt!));
	assert.deepEqual(rt!.stats.edits.by_tool, { write: 1, edit: 1, bash: 3 });
	const results = raised.filter((r) => r.hook === "tool.result").map((r) => r.fields);
	assert.deepEqual(results.map((f) => f.tool), ["bash", "write", "edit", "bash", "bash", "bash", "read"]);
	const pair = results.slice(4, 6);
	assert.deepEqual(pair.map((f) => f.paths_exact), [false, false]);
	assert.ok(pair.every((f) => (f.paths as string[]).every((p) => p === "p1.txt" || p === "p2.txt")));
	assert.deepEqual([...new Set(pair.flatMap((f) => f.paths as string[]))].sort(), ["p1.txt", "p2.txt"]);
	assert.deepEqual(results[0]!.paths, ["README.md", "shell.txt"]);
	assert.equal(results[0]!.paths_exact, true);
	assert.deepEqual(results[3]!.paths, [], "a bash call that changed nothing");
	assert.deepEqual(results[1]!.paths, ["w.txt"]);
	assert.match(String(results[6]!.output_head), /base/);
	assert.equal(results[6]!.is_error, false);
	assert.deepEqual((results[0]!.actor as { name: string }).name, "manager");
	const usage = raised.filter((r) => r.hook === "usage.update").map((r) => r.fields.delta_usd as number);
	assert.equal(usage.length, rt!.agents.get("manager")!.usage.llmCalls);
	assert.ok(usage.every((d) => d > 0));
	assert.deepEqual(rt!.errors, []);
});

// ---------------------------------------------------------------- retries (B-6), system prompt hash

test("model-call retries: total counts calls retried at least once, exhausted the ones whose retries ran out (a cancelled retry is not); every agent's system prompt is hashed", async () => {
	const rt = await v2Runtime({ start: false });
	rt.members.set("m1", member("m1"));
	const a: AgentHandle = await createAgent(rt, { name: "m1", role: "member", cwd: rt.o.repo, model: rt.o.workerModel, thinking: "off", appendPrompt: "You are m1.", customTools: () => [] });
	const emit = (ev: Record<string, unknown>) => (a.session as unknown as { _emit(e: unknown): void })._emit(ev);
	emit({ type: "auto_retry_start", attempt: 1, maxAttempts: 4, delayMs: 1, errorMessage: "overloaded" });
	emit({ type: "auto_retry_start", attempt: 2, maxAttempts: 4, delayMs: 2, errorMessage: "overloaded" });
	emit({ type: "auto_retry_end", success: true, attempt: 2 });
	emit({ type: "auto_retry_start", attempt: 1, maxAttempts: 4, delayMs: 1, errorMessage: "overloaded" });
	emit({ type: "auto_retry_end", success: false, attempt: 4, finalError: "overloaded" });
	emit({ type: "auto_retry_start", attempt: 1, maxAttempts: 4, delayMs: 1, errorMessage: "overloaded" });
	emit({ type: "auto_retry_end", success: false, attempt: 1, finalError: "Retry cancelled" });
	assert.deepEqual(rt.stats.model_call_retries, { total: 3, exhausted: 1 });
	assert.match(a.systemPromptSha256 ?? "", /^[0-9a-f]{64}$/);
	assert.equal(a.systemPromptSha256, promptSha256(a.session.systemPrompt));
	assert.ok(a.session.systemPrompt.includes("You are m1."));
	assert.equal(rt.members.get("m1")!.system_prompt_sha256, a.systemPromptSha256, "the member record carries it");
	const s = buildSummary2(rt, { startedIso: "2026-12-01T10:00:00.000Z", baseSha: null, endReason: "authority_done", autoCommitted: false, commitsUndone: 0 });
	assert.equal(s.members[0]!.system_prompt_sha256, a.systemPromptSha256);
	assert.deepEqual([s.validity, s.infra_reason], ["infra_invalid", "model_api"]);
	a.session.dispose();
});
