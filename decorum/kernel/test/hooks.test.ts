// The hook bus (W1.3; Q-M1-3, and Q-M1-4's wall clock against a looping rule): dispatch in rule-key order,
// resolution (refuse > defer > allow), notifications, effect_not_accepted, probes (F-13a), the evaluate/record
// split of trial.end, decision rows and state.decisions, the hooks M1 raises, and declared-only hooks. The bus is
// driven directly with a recording host and the fixture rules of test/fixtures/rules (one per raised hook, one for a
// declared-only hook), and through scripted trials against a version folder given to helpers.ts runTrial (TEST_VERSION_DIR_ENV) or as RuntimeOptions.versionDir.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { RuleValue, RulebookView } from "../src/api.ts";
import { HOOKS } from "../src/api.ts";
import { RULE_TEXT_MAX_CHARS } from "../src/constants.ts";
import type { ForumEvent } from "../src/forum.ts";
import type { HookHost, RuleError } from "../src/hooks.ts";
import { HookBus, KERNEL_ACTOR, RAISED_HOOKS, actorOf, loadRules, threadRef } from "../src/hooks.ts";
import { RuleConfigError } from "../src/registry.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import { BASE_RULEBOOK, legacyRulebookView } from "../src/rulebook.ts";
import { loadRuleFile } from "../src/sandbox.ts";
import type { StateAgent, StateSource } from "../src/state.ts";
import { buildStateData } from "../src/state.ts";
import { ForumRuntime } from "../src/trial.ts";
import { call, runTrial, say, scriptedRuntime, tempDir, TEST_VERSION_DIR_ENV, V0_DIR } from "./helpers.ts";

const FIXTURES = join(import.meta.dirname, "fixtures", "rules");
const V0 = join(import.meta.dirname, "..", "..", "versions", "v000-base0", "rules");
const NOW_MS = Date.parse("2026-12-02T12:00:00.000Z");
const HOOK_STATUS = join(import.meta.dirname, "..", "..", "evolver", "contracts", "hook-status.md");

const fx = (key: string) => join(FIXTURES, `${key}.ts`);
const v0 = (key: string) => join(V0, `${key}.ts`);
const BASE_FORUM = legacyRulebookView(BASE_RULEBOOK).forum;

interface Logged {
	refusals: Array<{ agent: string; tool: string; rule: string; reason: string; also: readonly string[] }>;
	errors: Array<RuleError & { agent: string }>;
	notes: Array<{ agents: readonly string[]; text: string }>;
	stateBuilds: number;
}

const agent = (loop: boolean, waiting = false): StateAgent => ({ role: "worker", loop: loop || null, waiting: waiting || null, nudges: 0, usage: { costUsd: 0, llmCalls: 0 } });

/** A bus over the given rule files and forum values, with a host that records what the bus asks it to do. */
function harness(files: string[], forum: { [key: string]: RuleValue } = {}, src: Partial<StateSource> = {}) {
	const view: RulebookView = { name: "t", description: "", limits: { usd_per_trial: null, wall_clock_sec: 60 }, forum: { ...BASE_FORUM, ...forum }, thread_types: {}, norms: "" };
	const log: Logged = { refusals: [], errors: [], notes: [], stateBuilds: 0 };
	let seq = 0;
	const host: HookHost = {
		manager: "authority",
		now: () => NOW_MS,
		rulebook: () => view,
		stateData: (decisions) => {
			log.stateBuilds++;
			return buildStateData({
				nowMs: NOW_MS,
				startedAtMs: NOW_MS - 5000,
				manager: "authority",
				rulebook: view,
				threads: [],
				posts: () => [],
				assignments: [],
				agents: new Map(),
				toolCalls: new Map(),
				...src,
				decisions,
			});
		},
		refusal: (agent, tool, rule, reason, also) => {
			log.refusals.push({ agent, tool, rule, reason, also });
			return { seq: ++seq, at: new Date(NOW_MS).toISOString() };
		},
		ruleError: (agent, e) => log.errors.push({ agent, ...e }),
		notify: (agents, text) => log.notes.push({ agents, text }),
	};
	return { bus: new HookBus(files.map((f) => loadRuleFile(f)), host), log };
}

const toolCall = (name: string, tool: string) => ({ actor: actorOf(name), thread: null, task: null, tool, input: { path: "a.py" }, paths: ["a.py"], mutating: tool === "write" || tool === "edit" });

test("only the seven hooks hook-status.md marks raised from M1 can be raised; any other throws", () => {
	const raisedFromM1 = [...readFileSync(HOOK_STATUS, "utf8").matchAll(/^\| H-\d+ \| `([a-z.]+)` \| raised from M1 \|$/gm)].map((m) => m[1]);
	assert.deepEqual([...RAISED_HOOKS].sort(), raisedFromM1.sort());
	const { bus } = harness([fx("fx.clock_tick")]);
	for (const hook of HOOKS.filter((h) => !(RAISED_HOOKS as readonly string[]).includes(h)))
		assert.throws(() => bus.evaluate(hook as never, { actor: KERNEL_ACTOR, thread: null, task: null } as never), /declared, raised from M4/, hook);
	assert.throws(() => bus.evaluate("no.such" as never, {} as never), /not a hook/);
});

/** SHA-256 of decorum/kernel/src/api.ts at the tag phase1-contracts (MC). M1 to M3 do not touch api.ts (05 M3). */
const API_TS_AT_PHASE1_CONTRACTS = "aa6e68670d47a780c7ffab556da7e6f96de4b208f91ae71d5e873730a5afaf02";

test("Q-M3-7: api.ts is still the file tagged phase1-contracts (pinned hash; and the tag's bytes when the tag is in this clone)", () => {
	const file = join(import.meta.dirname, "..", "src", "api.ts");
	const bytes = readFileSync(file);
	assert.equal(createHash("sha256").update(bytes).digest("hex"), API_TS_AT_PHASE1_CONTRACTS);
	const tagged = spawnSync("git", ["show", "phase1-contracts:decorum/kernel/src/api.ts"], { cwd: import.meta.dirname, maxBuffer: 16 * 1024 * 1024 });
	if (tagged.status === 0) assert.ok(tagged.stdout.equals(bytes), "api.ts equals the tagged file byte for byte");
});

test("a handler for a declared-only hook (clock.tick) loads and is never called", () => {
	const { bus, log } = harness([fx("fx.clock_tick")]);
	assert.deepEqual(bus.rules[0]!.info.hooks, ["clock.tick", "tool.call"]);
	const o = bus.raise("tool.call", toolCall("w1", "read"), { agent: "w1", tool: "read" });
	assert.equal(o.effect, "allow");
	assert.deepEqual(log, { refusals: [], errors: [], notes: [], stateBuilds: 1 }, "its clock.tick handler throws if called");
	assert.deepEqual([...bus.raised], ["tool.call"]);
});

test("refusal: rule-key order, the first refuser's reason, the others in also_refused, one row, a state.decisions entry with effect", () => {
	const { bus, log } = harness([fx("fx.tool_call"), v0("authority")], { "fx.tool_call": "refuse" });
	assert.deepEqual(bus.rules.map((r) => r.info.key), ["authority", "fx.tool_call"], "sorted by key, not by load order");
	const o = bus.raise("tool.call", toolCall("authority", "write"), { agent: "authority", tool: "write" });
	assert.equal(o.effect, "refuse");
	assert.equal(o.rule, "authority");
	assert.match(o.reason!, /^Under this rulebook the authority manages/);
	assert.deepEqual(o.alsoRefused, ["fx.tool_call"]);
	assert.deepEqual(log.refusals, [{ agent: "authority", tool: "write", rule: "authority", reason: o.reason, also: ["fx.tool_call"] }]);
	assert.equal(bus.decisions.length, 1);
	const d = bus.decisions[0]!;
	assert.deepEqual(d, { seq: 1, at: "2026-12-02T12:00:00.000Z", rule: "authority", hook: "tool.call", effect: "refuse", actor: { name: "authority", role: "manager" }, task: null, thread: null });
	assert.ok(!("outcome" in d), "S-9: effect, never outcome");
	// a worker's write: authority allows, the fixture alone refuses, also_refused is empty and left out of the row
	const w = bus.raise("tool.call", toolCall("w1", "write"), { agent: "w1", tool: "write" });
	assert.deepEqual([w.rule, w.alsoRefused], ["fx.tool_call", []]);
	assert.deepEqual(log.refusals[1]!.also, []);
});

test("a spawn exceeding both worker caps gets the live cap's reason, as before the hook bus (Q-M1-3)", () => {
	const agents = new Map([["w1", agent(true)], ["w2", agent(true, true)]]);
	const assignments = ["w1", "w2", "w3"].map((worker) => ({ worker, persona: "p", status: "working", assignedAt: "2026-12-02T11:59:00.000Z" }));
	const { bus } = harness([v0("budget.max_workers_total"), v0("budget.max_live_workers")], { "budget.max_live_workers": 2, "budget.max_workers_total": 3 }, { agents, assignments });
	const o = bus.evaluate("member.spawn", { actor: actorOf("authority"), thread: null, task: null, members: [{ name: "w4", role_card: null, persona: "p" }], count: 1, cause: "assign_workers" });
	assert.equal(o.rule, "budget.max_live_workers");
	assert.equal(o.reason, "At most 2 workers may work at once; 2 are working and you asked for 1 more. Wait for one to finish, or assign fewer.");
	assert.deepEqual(o.alsoRefused, ["budget.max_workers_total"]);
});

test("member.spawn raised with its fixture rule (R-16a): allow, refuse, notify; an effect it does not accept; a long reason", () => {
	const fields = { actor: actorOf("authority"), thread: null, task: null, members: [{ name: "w1", role_card: null, persona: "p" }], count: 1, cause: "assign_workers" as const };
	const run = (value: string) => {
		const { bus, log } = harness([fx("fx.member_spawn")], { "fx.member_spawn": value });
		return { o: bus.raise("member.spawn", fields, { agent: "authority", tool: "assign_workers" }), log };
	};
	const allowed = run("allow");
	assert.deepEqual([allowed.o.effect, allowed.log], ["allow", { refusals: [], errors: [], notes: [], stateBuilds: 1 }]);
	const refused = run("refuse");
	assert.deepEqual([refused.o.effect, refused.o.rule, refused.o.reason], ["refuse", "fx.member_spawn", "fx.member_spawn refuses member.spawn by authority"]);
	assert.deepEqual(refused.log.refusals, [{ agent: "authority", tool: "assign_workers", rule: "fx.member_spawn", reason: refused.o.reason, also: [] }]);
	const notified = run("notify");
	assert.equal(notified.o.effect, "allow");
	assert.deepEqual(notified.log.notes, [{ agents: ["authority"], text: "fx.member_spawn saw member.spawn by authority" }]);
	const wrong = run("wrong");
	assert.equal(wrong.o.effect, "allow");
	assert.deepEqual(wrong.log.errors.map((e) => [e.rule, e.hook, e.code]), [["fx.member_spawn", "member.spawn", "effect_not_accepted"]]);
	assert.equal(run("long").o.reason!.length, RULE_TEXT_MAX_CHARS);
});

test("notifications are collected from every handler whatever the outcome; an allow logs nothing", () => {
	const { bus, log } = harness([fx("fx.tool_call"), v0("authority")], { "fx.tool_call": "notify" });
	const o = bus.raise("tool.call", toolCall("authority", "edit"), { agent: "authority", tool: "edit" });
	assert.equal(o.effect, "refuse");
	assert.deepEqual(log.notes, [{ agents: ["authority"], text: "fx.tool_call saw tool.call by authority" }]);
	const before = log.refusals.length;
	const allowed = bus.raise("tool.call", toolCall("w1", "edit"), { agent: "w1", tool: "edit" });
	assert.equal(allowed.effect, "allow");
	assert.equal(log.refusals.length, before, "an allow writes no row");
	assert.equal(log.notes.length, 2, "the notify accompanies the allow too");
	assert.equal(bus.decisions.length, 1);
});

test("the state view is built once per raise, and only when an active rule handles the hook", () => {
	const { bus, log } = harness([fx("fx.thread_post"), fx("fx.task_close")]);
	bus.raise("tool.call", toolCall("w1", "read"), { agent: "w1", tool: "read" });
	assert.equal(log.stateBuilds, 0);
	bus.raise("thread.post", { actor: actorOf("w1"), thread: threadRef("T1"), task: null, text: "hi", mentions: [], kind: "note" }, { agent: "w1", tool: "post" });
	assert.equal(log.stateBuilds, 1);
});

test("an effect the hook does not accept is discarded and logged effect_not_accepted; it is never converted", () => {
	const { bus, log } = harness([fx("fx.thread_post")], { "fx.thread_post": "wrong" });
	const o = bus.raise("thread.post", { actor: actorOf("w1"), thread: threadRef("T1"), task: null, text: "hi", mentions: [], kind: "note" }, { agent: "w1", tool: "post" });
	assert.equal(o.effect, "allow");
	assert.deepEqual(log.refusals, []);
	assert.equal(log.errors.length, 1);
	assert.deepEqual([log.errors[0]!.rule, log.errors[0]!.hook, log.errors[0]!.code, log.errors[0]!.agent], ["fx.thread_post", "thread.post", "effect_not_accepted", "w1"]);
});

test("a refusal reason is truncated to RULE_TEXT_MAX_CHARS (F-13)", () => {
	const { bus } = harness([fx("fx.thread_read")], { "fx.thread_read": "long" });
	const o = bus.evaluate("thread.read", { actor: actorOf("w1"), thread: threadRef("T1"), task: null });
	assert.equal(o.reason!.length, RULE_TEXT_MAX_CHARS);
});

test("a probe (member.resume, F-13a) answers without logging a decision and drops notifications", () => {
	const agents = new Map([["w1", agent(true)], ["w2", agent(false)]]);
	const assignments = ["w1", "w2"].map((worker) => ({ worker, persona: "p", status: worker === "w2" ? "finished" : "working", assignedAt: "2026-12-02T11:59:00.000Z" }));
	const { bus, log } = harness([v0("budget.max_live_workers"), fx("fx.member_resume")], { "budget.max_live_workers": 1, "fx.member_resume": "notify" }, { agents, assignments });
	const o = bus.probe("member.resume", { actor: KERNEL_ACTOR, thread: null, task: null, member: "w2", cause: "post" });
	assert.equal(o.effect, "refuse");
	assert.equal(o.reason, "At most 1 workers may work at once; 1 are working.");
	assert.deepEqual(o.notifications, []);
	assert.deepEqual([log.refusals, log.notes, log.errors, bus.decisions], [[], [], [], []]);
	assert.ok(bus.raised.has("member.resume"), "a probe raise counts as raised (hook-status.md)");
});

test("trial.end: evaluate changes nothing; record writes the end_turn row, or only the side effects at the wake limit", () => {
	const { bus, log } = harness([v0("budget.min_workers_total"), fx("fx.trial_end")], { "budget.min_workers_total": 3, "fx.trial_end": "notify" });
	const at = { agent: "authority", tool: "end_turn" };
	const o = bus.evaluate("trial.end", { actor: actorOf("authority"), thread: null, task: null, open_tasks: [] });
	assert.equal(o.effect, "refuse");
	assert.match(o.reason!, /^Under this rulebook the task is done by a team of at least 3 workers, and you have started 0\./);
	assert.deepEqual([log.refusals.length, log.notes.length, bus.decisions.length], [0, 0, 0]);
	bus.record(o, at, { decision: false });
	assert.deepEqual([log.refusals.length, log.notes.length, bus.decisions.length], [0, 1, 0]);
	bus.record(o, at);
	assert.deepEqual(log.refusals.map((r) => [r.agent, r.tool, r.rule]), [["authority", "end_turn", "budget.min_workers_total"]]);
	assert.equal(bus.decisions[0]!.hook, "trial.end");
});

test("defer in M1: resolved per F-8, then treated as allow at the finish call site with a rule error", () => {
	const { bus, log } = harness([fx("fx.task_close"), v0("closing")], { "fx.task_close": "defer", closing: "self" });
	const fields = { actor: actorOf("w1"), thread: threadRef("T1"), task: null, summary: "done", evidence: null, owner: "w1" };
	const o = bus.raise("task.close", fields, { agent: "w1", tool: "finish" });
	assert.deepEqual([o.effect, o.rule, o.reason], ["defer", "fx.task_close", "fx.task_close asks the manager"]);
	assert.deepEqual(log.refusals, []);
	assert.deepEqual(log.errors.map((e) => [e.rule, e.code]), [["fx.task_close", "effect_not_accepted"]]);
	// a refusal beats a defer, and the deferring rule is named in alsoDeferred
	const { bus: b2 } = harness([fx("fx.task_close"), v0("closing")], { "fx.task_close": "defer", closing: "evidence" });
	const r = b2.evaluate("task.close", fields);
	assert.deepEqual([r.effect, r.rule, r.alsoDeferred], ["refuse", "closing", ["fx.task_close"]]);
});

test("the state view a rule reads holds the decisions (with effect), the members and the legacy thread type", () => {
	const agents = new Map([["w1", agent(true)]]);
	const assignments = [{ worker: "w1", persona: "p", status: "working", assignedAt: "2026-12-02T11:59:00.000Z" }, { worker: "w2", persona: "q", status: "working", assignedAt: "2026-12-02T11:59:30.000Z" }];
	const threads = [{ id: "T1", title: "t", goal: "g", owner: "authority", participants: ["authority", "w1"], status: "open" as const, openedAt: "2026-12-02T11:58:00.000Z" }];
	const posts = () => [{ id: "P1", author: "w1", text: "hello", mentions: [], at: "2026-12-02T11:59:10.000Z" }];
	const { bus, log } = harness([fx("fx.thread_read"), fx("fx.thread_post")], { "fx.thread_read": "state", "fx.thread_post": "refuse" }, { agents, assignments, threads, posts });
	bus.raise("thread.post", { actor: actorOf("w2"), thread: threadRef("T1"), task: null, text: "x", mentions: [], kind: "note" }, { agent: "w2", tool: "post" });
	bus.raise("thread.read", { actor: actorOf("w1"), thread: threadRef("T1"), task: null }, { agent: "w1", tool: "read_thread" });
	assert.deepEqual(JSON.parse(log.notes.at(-1)!.text), {
		decisions: [["fx.thread_post", "thread.post", "refuse", false]],
		members: [["w1", "working"], ["w2", "unspawned"]],
		threads: [["T1", "legacy", 1]],
		limits: [60, "all"],
	});
});

test("asynchronous rule errors (rejected promises from a rule's realm) are drained into the next raise's rule errors", () => {
	const hooksUrl = new URL("../src/hooks.ts", import.meta.url).href;
	const sandboxUrl = new URL("../src/sandbox.ts", import.meta.url).href;
	const script = `
		import { createContext, runInContext } from "node:vm";
		import { HookBus, actorOf } from ${JSON.stringify(hooksUrl)};
		import { trackRealm } from ${JSON.stringify(sandboxUrl)};
		const ctx = createContext({}, { microtaskMode: "afterEvaluate" });
		trackRealm(runInContext("Promise.prototype", ctx), { file: "fx.async.ts", key: "fx.async", lastHook: "tool.call" });
		runInContext("Promise.reject(new Error('dropped'));", ctx);
		const errors = [];
		const host = { manager: "authority", now: () => 0, rulebook: () => ({ forum: {}, thread_types: {} }), stateData: () => ({}),
			refusal: () => ({ seq: 1, at: "" }), ruleError: (agent, e) => errors.push([agent, e.rule, e.hook, e.code]), notify: () => {} };
		setTimeout(() => {
			const bus = new HookBus([], host);
			bus.raise("tool.call", { actor: actorOf("w1"), thread: null, task: null, tool: "read", input: {}, paths: [], mutating: false }, { agent: "w1", tool: "read" });
			console.log(JSON.stringify(errors));
		}, 50);
	`;
	const r = spawnSync(process.execPath, ["--input-type=module", "-e", script], { encoding: "utf8", timeout: 60_000 });
	assert.equal(r.status, 0, r.stderr);
	assert.deepEqual(JSON.parse(r.stdout.trim().split("\n").at(-1)!), [["w1", "fx.async", "tool.call", "threw"]]);
});

// ---------- the kernel: rules loaded at trial start, hooks raised by a trial ----------

/** A version folder in a temp dir holding these rule files (copied), and runs `fn` with helpers.ts's TEST_VERSION_DIR_ENV set to it. */
async function withVersion<T>(files: string[], fn: () => Promise<T>): Promise<T> {
	const dir = tempDir("decorum-version-");
	mkdirSync(join(dir, "rules"));
	for (const f of files) copyFileSync(f, join(dir, "rules", f.split("/").at(-1)!));
	const before = process.env[TEST_VERSION_DIR_ENV];
	process.env[TEST_VERSION_DIR_ENV] = dir;
	try {
		return await fn();
	} finally {
		if (before === undefined) delete process.env[TEST_VERSION_DIR_ENV];
		else process.env[TEST_VERSION_DIR_ENV] = before;
	}
}

const events = (outDir: string): ForumEvent[] => readFileSync(join(outDir, "forum.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l) as ForumEvent);
const ruleErrors = (outDir: string) => events(outDir).filter((e): e is Extract<ForumEvent, { kind: "note" }> => e.kind === "note" && e.agent === "kernel" && e.text.startsWith("rule_error "));

test("forum mode loads v000-base0 at trial start; single, vote and peer review load no rules and raise no hooks (K-6)", async () => {
	const { rt, authority, worker } = await scriptedRuntime({});
	const make = (mode: "forum" | "single" | "vote" | "peer-review", versionDir: string | null = V0_DIR) =>
		new ForumRuntime({ instruction: "x", repo: tempDir(), outDir: tempDir(), mode, rulebook: BASE_RULEBOOK, versionDir: versionDir ?? undefined, modelRuntime: rt, authorityModel: authority, workerModel: worker, authorityThinking: "off", workerThinking: "off", log: () => undefined });
	assert.deepEqual(make("forum").hooks!.rules.map((r) => r.info.key), readdirSync(V0).filter((f) => !f.endsWith(".test.ts")).map((f) => f.slice(0, -3)).sort());
	for (const mode of ["single", "vote", "peer-review"] as const) {
		const runtime = make(mode);
		assert.equal(runtime.hooks, null, mode);
		assert.throws(() => runtime.bus(), /no hook is raised in/);
	}
	// a broken rule file stops the trial before anything runs, naming the file (exit 2 from the CLI, R-16)
	const bad = tempDir();
	mkdirSync(join(bad, "rules"));
	writeFileSync(join(bad, "rules", "fx.bad.ts"), 'import { x } from "./y.ts";\nconst rule = () => x;\nexport default rule;\n');
	assert.throws(() => make("forum", bad), (e: unknown) => e instanceof RuleConfigError && e.message.startsWith(join(bad, "rules", "fx.bad.ts")));
	// forum mode without a version folder is a programming error (main.ts always passes --version-dir); the others need none
	assert.throws(() => make("forum", null), /forum mode needs the version folder/);
	assert.equal(make("single", null).versionDir, null);
	assert.equal(loadRules(V0_DIR).length, 7);
});

test("a forum trial raises its hooks through the bus; a declared-only handler in the version is never called", async () => {
	const files = [...readdirSync(V0).filter((f) => !f.endsWith(".test.ts")).map((f) => join(V0, f)), fx("fx.clock_tick")];
	const { summary, outDir, runtime } = await withVersion(files, () =>
		runTrial(
			{
				authority: ({ step, seen }) => {
					if (step === 0) return call("open_thread", { title: "t", goal: "g" });
					if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "i" }] });
					if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
					return say("done");
				},
				w1: ({ step }) => {
					if (step === 0) return call("read_thread", { thread: "T1" });
					if (step === 1) return call("post", { thread: "T1", text: "hi" });
					if (step === 2) return call("finish", { summary: "done" });
					return say("ok");
				},
			},
			{ rulebook: { budget: { ...BASE_RULEBOOK.budget, min_workers_total: 1 } } },
		),
	);
	assert.equal(summary.end_reason, "authority_done");
	assert.ok(runtime.hooks!.rules.some((r) => r.info.key === "fx.clock_tick"));
	assert.deepEqual(ruleErrors(outDir), []);
	assert.deepEqual([...runtime.hooks!.raised].sort(), ["member.spawn", "task.close", "thread.post", "thread.read", "tool.call", "trial.end"]);
	assert.deepEqual(runtime.toolCalls.get("w1")!.map((c) => [c.tool, c.is_error]), [["read_thread", false], ["post", false], ["finish", false]]);
	assert.equal(summary.refusals.length, 0);
});

test("with a looping rule installed, a 1 s wall clock still stops a scripted trial (Q-M1-4)", async () => {
	const t0 = Date.now();
	const { summary, outDir } = await withVersion([fx("fx.loop")], () =>
		runTrial({ authority: () => call("ls", {}) }, { extra: { wallClockSec: 1 } }),
	);
	assert.equal(summary.end_reason, "budget.wall_clock_sec");
	const errors = ruleErrors(outDir);
	assert.ok(errors.length >= 1, "each handler call is stopped and logged");
	assert.match(errors[0]!.text, /^rule_error fx\.loop tool\.call timeout \(actor authority\): ran longer than 1000 ms$/);
	// A wide sanity check: a stalled trial would never end (the timeout code above is what the test is about).
	assert.ok(Date.now() - t0 < 60_000, `the trial ended in ${Date.now() - t0} ms`);
});

test("a finished worker resumed when a slot frees is probed once (member.resume), so a failing rule logs one error per decision", async () => {
	const dir = tempDir("decorum-rule-");
	const throwing = join(dir, "fx.resume_throws.ts");
	writeFileSync(
		throwing,
		'const rule = () => ({\n\tkey: "fx.resume_throws", scope: ["forum"], enforcement: "prevented", value: { kind: "bool" }, default: true,\n\tdescribe: { true: "On.", false: "Off." },\n\ton: { "member.resume": () => { throw new Error("resume failed"); } },\n});\nexport default rule;\n',
	);
	const { summary, outDir } = await withVersion([join(V0, "budget.max_live_workers.ts"), throwing], () =>
		runTrial(
			{
				authority: ({ step, seen }) => {
					if (step === 0) return call("open_thread", { title: "t", goal: "g" });
					if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "i" }] });
					if (!seen.includes("w1 finished its assignment: first")) return call("wait", { timeout_sec: 30 });
					if (!seen.includes("Started w2")) return call("assign_workers", { thread: "T1", workers: [{ name: "w2", persona: "p", instructions: "i" }] });
					if (!seen.includes("Posted P1 in T1")) return call("post", { thread: "T1", text: "@w1 again" });
					if (!seen.includes("w1 finished its assignment: again")) return call("wait", { timeout_sec: 30 });
					return say("done");
				},
				w1: ({ seen }) => (seen.includes("@w1 again") ? (seen.includes("Finished; the authority") && seen.split("Finished; the authority").length > 2 ? say("ok") : call("finish", { summary: "again" })) : seen.includes("Finished; the authority") ? say("ok") : call("finish", { summary: "first" })),
				// w2 holds the one slot until the authority's post is in the thread
				w2: ({ seen }) => (seen.includes("Finished; the authority") ? say("ok") : seen.includes("@w1 again") ? call("finish", { summary: "done" }) : call("read_thread", { thread: "T1" })),
			},
			{ rulebook: { budget: { ...BASE_RULEBOOK.budget, max_live_workers: 1 } }, extra: { scheduler: new ManualScheduler() } },
		),
	);
	assert.equal(summary.end_reason, "authority_done");
	const notes = events(outDir).filter((e): e is Extract<ForumEvent, { kind: "note" }> => e.kind === "note");
	assert.ok(notes.some((n) => /w1 has new messages and will resume when a slot frees/.test(n.text)), "the post found the slot taken");
	// Two member.resume decisions: the post (refused by the live cap) and the freed slot (resumed). One error each.
	assert.deepEqual(
		ruleErrors(outDir).map((e) => e.text),
		Array(2).fill("rule_error fx.resume_throws member.resume threw (actor kernel): Error: resume failed"),
	);
});

test("the version folder in use is logged once at trial start, to runtime.log only (forum mode; no line in the other modes)", async () => {
	const lines: string[] = [];
	const { outDir } = await runTrial({ authority: () => say("done") }, { extra: { log: (l: string) => lines.push(l), scheduler: new ManualScheduler() } });
	const keys = readdirSync(V0).filter((f) => !f.endsWith(".test.ts")).map((f) => f.slice(0, -3)).sort();
	assert.deepEqual(lines.filter((l) => / version: /.test(l)).map((l) => l.replace(/^\[[^\]]*\] /, "")), [`version: ${join(V0, "..")} (${keys.length} rules: ${keys.join(", ")})`]);
	for (const f of ["summary.json", "forum.jsonl"]) if (existsSync(join(outDir, f))) assert.doesNotMatch(readFileSync(join(outDir, f), "utf8"), /v000-base0/, f);
	assert.ok(existsSync(join(outDir, "summary.json")));
	const single: string[] = [];
	await runTrial({ authority: () => say("done") }, { mode: "single", extra: { log: (l: string) => single.push(l), scheduler: new ManualScheduler() } });
	assert.deepEqual(single.filter((l) => / version: /.test(l)), []);
});
