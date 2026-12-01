// The rule-test harness (W1.4): testing.ts at the handler level, natively and through the sandbox.
// The v900-fixture rule tests (decorum/evolver/contracts/fixtures/v900-fixture/rules/*.test.ts) and the
// v000-base rule tests exercise it further.
import assert, { AssertionError } from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import type { RuleFactory } from "../src/api.ts";
import { RULE_TEXT_MAX_CHARS, STATE_HISTORY_MAX } from "../src/constants.ts";
import {
	RuleLoadError,
	assertAllows,
	assertDefers,
	assertNoErrors,
	assertNoOpDefault,
	assertNotifies,
	assertRefuses,
	assertRoutes,
	call,
	callHandler,
	calls,
	describeValue,
	kernel,
	loadRule,
	loadRuleFile,
	makeEvent,
	makeState,
	manager,
	member,
	resolveValue,
	runScriptedTrial,
	say,
	scriptedTrialModule,
	valuesOf,
} from "../src/testing.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = join(HERE, "..", "..", "..");
const V900 = join(REPO, "decorum", "evolver", "contracts", "fixtures", "v900-fixture", "rules");
const NOW = "2026-12-02T12:00:00.000Z";
const TMP = mkdtempSync(join(tmpdir(), "decorum-testing-"));
after(() => rmSync(TMP, { recursive: true, force: true }));

const taskClose = (await import(join(V900, "task.close.ts"))).default as RuleFactory;
const threadNotify = (await import(join(V900, "thread.notify.ts"))).default as RuleFactory;
const threadJoin = (await import(join(V900, "thread.join.ts"))).default as RuleFactory;
const teamMax = (await import(join(V900, "team.max.ts"))).default as RuleFactory<number | null>;
const managerEdits = (await import(join(V900, "manager.edits.ts"))).default as RuleFactory<boolean>;

/** A native factory for effect-acceptance checks: returns whatever `effects` says for the hook. */
const echo: RuleFactory = ({ allow, refuse, defer, notify, route }) => ({
	key: "echo",
	scope: ["forum"],
	enforcement: "prevented",
	value: { kind: "enum", values: ["allow", "refuse", "defer", "defer_m2", "notify", "route", "long", "throw", "promise"] },
	default: "allow",
	describe: { allow: "A.", refuse: "R.", defer: "D.", defer_m2: "D2.", notify: "N.", route: "Ro.", long: "L.", throw: "T.", promise: "P." },
	on: {
		"tool.call": ((_e: unknown, s: { manager: string }, v: string) => {
			switch (v) {
				case "refuse": return refuse("no");
				case "defer": return defer(s.manager, "ok?");
				case "defer_m2": return defer("m2");
				case "notify": return [notify(["manager"], "hi"), allow()];
				case "route": return route({ deliver: ["a"], queue: [] });
				case "long": return [refuse("r".repeat(900)), notify("m2", "t".repeat(900))];
				case "throw": throw new Error("boom");
				case "promise": return { then: () => undefined };
				default: return allow();
			}
		}) as never,
		"task.close": ((_e: unknown, s: { manager: string }, v: string) => (v === "defer" ? defer(s.manager) : allow())) as never,
	},
});

test("member, manager and kernel actors", () => {
	assert.deepEqual(member("m3"), { name: "m3", role: "member" });
	assert.deepEqual(manager(), { name: "manager", role: "manager" });
	assert.deepEqual(kernel(), { name: "kernel", role: "kernel" });
});

test("makeEvent: common defaults, hook defaults, deeply frozen, caller objects untouched", () => {
	const e = makeEvent("tool.call");
	assert.deepEqual(e, { hook: "tool.call", seq: 1, at: NOW, actor: { name: "m1", role: "member" }, thread: null, task: null, approved: null, tool: "", input: {}, paths: [], mutating: false });
	assert.ok(Object.isFrozen(e) && Object.isFrozen(e.actor) && Object.isFrozen(e.paths));
	const routing = { deliver: ["a"], queue: [] as string[] };
	const r = makeEvent("message.route", { routing });
	assert.deepEqual(r.routing, routing);
	assert.ok(!Object.isFrozen(routing));
	assert.equal(makeEvent("thread.post").kind, "note");
	assert.equal(makeEvent("task.close").evidence, null);
	assert.equal(makeEvent("tool.result").paths_exact, false);
	assert.deepEqual(makeEvent("plan.submit").plan, { tasks: [], team: [], threads: [] });
	assert.equal(makeEvent("member.spawn", { count: 2 }).count, 2);
	assert.throws(() => makeEvent("tool.cal" as "tool.call"), /unknown hook/);
});

test("makeState: an empty trial at its start; the rulebook falls back to section 9's base", () => {
	const s = makeState();
	assert.deepEqual(s.clock, { now: NOW, started_at: NOW, elapsed_sec: 0 });
	assert.equal(s.manager, "manager");
	assert.deepEqual(s.limits, { usd_per_trial: 10, wall_clock_sec: 9000, spent_usd: 0, remaining_usd: 10, remaining_sec: 9000 });
	assert.deepEqual(s.plan, { revision: 0, submitted: false, tasks: {} });
	assert.deepEqual([s.members, s.threads, s.requests, s.decisions], [{}, {}, [], []]);
	assert.equal(s.rulebook.name, "base-1");
	assert.ok(Object.isFrozen(s) && Object.isFrozen(s.rulebook.forum));
	assert.throws(() => {
		(s as { manager: string }).manager = "x";
	}, TypeError);
});

test("makeState: defaults per entry, merged rulebook, limits and histories capped at STATE_HISTORY_MAX", () => {
	const s = makeState({
		clock: { elapsed_sec: 600, now: "2026-12-02T12:10:00.000Z" },
		limits: { spent_usd: 4 },
		rulebook: { forum: { "team.min": 2 }, thread_types: { review: { description: "R.", auto_open: false, auto_join: false } } },
		plan: { revision: 1, submitted: true, tasks: [{ id: "K1", owner: "m1", files: ["src/**"] }, { id: "K2", owner: "m2", depends_on: ["K1", "K9"] }, { id: "K3", owner: "m1", depends_on: ["K1"], state: "closed" }, { id: "K4", depends_on: ["K3"] }] },
		members: [{ name: "m1" }, { name: "m2", state: "idle" }],
		threads: [{ id: "T1", participants: ["manager", "m1"] }],
		posts: { T1: Array.from({ length: 250 }, (_, i) => ({ id: `P${i}`, author: i % 2 ? "m1" : "manager", at: NOW, kind: "note" as const, mentions: [], chars: 3 })) },
		toolCalls: { m1: [{ tool: "bash", command: "pytest" }, { tool: "write", paths: ["a"] }] },
		effects: { "thread.post": [{ seq: 3, at: NOW, hook: "thread.post", effect: "refuse", recipients: ["m1"], task: null, thread: "T1" }] },
		decisions: Array.from({ length: 205 }, (_, i) => ({ seq: i, at: NOW, rule: "r", hook: "tool.call" as const, effect: "refuse" as const, actor: member("m1"), task: null, thread: null })),
	});
	assert.deepEqual(s.limits, { usd_per_trial: 10, wall_clock_sec: 9000, spent_usd: 4, remaining_usd: 6, remaining_sec: 8400 });
	assert.equal(s.rulebook.forum["team.min"], 2);
	assert.equal(s.rulebook.forum["team.max"], 6);
	assert.deepEqual(Object.keys(s.rulebook.thread_types), ["general", "work", "review"]);
	assert.equal(s.task("K1")!.state, "pending");
	assert.equal(s.task("K1")!.created_by, "manager");
	assert.equal(s.task("constructor"), null);
	assert.equal(s.member("m1")!.state, "working");
	assert.equal(s.member("m1")!.spawned_at, "2026-12-02T12:10:00.000Z");
	assert.equal(s.member("manager"), null);
	const t1 = s.thread("T1")!;
	assert.deepEqual([t1.type, t1.owner, t1.posts, t1.posts_by.m1, t1.status], ["general", "manager", 250, 125, "open"]);
	assert.equal(s.posts("T1").length, STATE_HISTORY_MAX);
	assert.equal(s.posts("T1")[0]!.id, "P50");
	assert.deepEqual(s.posts("T9"), []);
	assert.deepEqual(s.toolCalls("m1").map((c) => [c.seq, c.tool, c.command, c.is_error, c.exit_code]), [[1, "bash", "pytest", false, null], [2, "write", "", false, null]]);
	assert.equal(s.effects("thread.post").length, 1);
	assert.equal(s.decisions.length, STATE_HISTORY_MAX);
	assert.deepEqual(s.tasksOf("m1").map((t) => t.id), ["K1", "K3"]);
	assert.deepEqual(s.dependentsOf("K1").map((t) => t.id), ["K2", "K3"]);
	assert.deepEqual(s.openDependencies("K2").map((t) => t.id), ["K1"]);
	assert.deepEqual(s.openDependencies("K4"), []);
	assert.deepEqual(s.ownersOfFile("src/a/b.ts"), ["m1"]);
	assert.deepEqual(s.ownersOfFile("README.md"), []);
	assert.equal(s.minutesSince(NOW), 10);
});

test("makeState reads ../rulebook.yaml of the test file (v000-base's base-1 rulebook); a thread defaults to its first thread type", () => {
	const dir = join(TMP, "v-base1");
	mkdirSync(join(dir, "rules"), { recursive: true });
	copyFileSync(join(REPO, "decorum", "versions", "v000-base", "rulebook.yaml"), join(dir, "rulebook.yaml"));
	const testing = new URL("../src/testing.ts", import.meta.url).href;
	writeFileSync(
		join(dir, "rules", "probe.test.ts"),
		`import assert from "node:assert/strict";
import { test } from "node:test";
import { makeState } from ${JSON.stringify(testing)};
test("base-1", () => {
	const s = makeState({ threads: [{ id: "T1" }] });
	assert.equal(s.rulebook.name, "base-1");
	assert.equal(s.rulebook.forum["team.max_live"], 4);
	assert.deepEqual(Object.keys(s.rulebook.thread_types), ["general", "work"]);
	assert.equal(s.rulebook.thread_types.work["thread.join"], "assigned");
	assert.equal(s.thread("T1").type, "general");
});
`,
	);
	writeFileSync(join(TMP, "package.json"), '{ "type": "module" }');
	const env = { ...process.env };
	delete env.NODE_TEST_CONTEXT; // run as a top-level test runner, not as this runner's child
	const r = spawnSync(process.execPath, ["--test", "--test-reporter=tap", join(dir, "rules", "probe.test.ts")], { encoding: "utf8", timeout: 60_000, env });
	assert.equal(r.status, 0, r.stdout + r.stderr);
	assert.match(r.stdout, /# pass 1/);
	// a rulebook in the base-0 format of M1 to M3 (v000-base0's, deleted at M4 W4.14) is refused, naming the file
	copyFileSync(join(REPO, "base_forum", "rulebooks", "base-0.yaml"), join(dir, "rulebook.yaml"));
	const old = spawnSync(process.execPath, ["--test", "--test-reporter=tap", join(dir, "rules", "probe.test.ts")], { encoding: "utf8", timeout: 60_000, env });
	assert.notEqual(old.status, 0);
	assert.match(old.stdout + old.stderr, /unknown top-level section "visibility"/);
});

test("callHandler natively and through the sandbox gives the same outcomes", () => {
	const sandboxed = loadRuleFile(join(V900, "task.close.ts"));
	for (const rule of [taskClose, sandboxed]) {
		const close = (actor = member("m1"), evidence: string | null = null) => makeEvent("task.close", { actor, task: "K1", owner: "m1", summary: "Done.", evidence });
		const o = callHandler(rule, "task.close", close(member("m2")), makeState(), "self");
		assertRefuses(o, "Only the task's owner or the manager can close it.");
		assert.equal(o.called, true);
		assert.ok(o.ms >= 0);
		assertAllows(callHandler(rule, "task.close", close(), {}, "self"));
		assertRefuses(callHandler(rule, "task.close", close(), {}, "evidence"), /commands you ran/);
		assertDefers(callHandler(rule, "task.close", close(), {}, "manager"), "manager");
		assertAllows(callHandler(rule, "task.close", { actor: manager(), task: "K1", owner: "m1" }, {}, "manager"));
		// An approved re-raise ignores the defer (F-19).
		assertAllows(callHandler(rule, "task.close", { actor: member("m1"), owner: "m1", approved: { by: "manager", request: "R1" } }, {}, "manager"));
	}
	const s = makeState({ threads: [{ id: "T1", type: "general", participants: ["manager", "m1", "m2"] }] });
	const route = { actor: kernel(), thread: { id: "T1", type: "general" }, message: { kind: "post" as const, seq: 1, thread: "T1", post: { id: "P1", author: "m1", at: NOW, kind: "note" as const, mentions: ["m2"], chars: 3 } }, routing: { deliver: ["manager", "m2"], queue: [] } };
	for (const rule of [threadNotify, loadRuleFile(join(V900, "thread.notify.ts"))]) assertRoutes(callHandler(rule, "message.route", route, s, "mentions"), { deliver: ["m2"], queue: [] });
});

test("callHandler: not called without a handler or out of scope (R-8a); a value outside the spec throws", () => {
	const noHandler = callHandler(taskClose, "tool.call", {}, {}, "self");
	assert.equal(noHandler.called, false);
	assertAllows(noHandler);
	// thread.join is thread_type-only: with no thread it is not called.
	assert.equal(callHandler(threadJoin, "thread.join", { member: "m1", cause: "self" }, {}, "assigned").called, false);
	assert.equal(callHandler(threadJoin, "thread.join", { member: "m1", cause: "self", thread: { id: "T1", type: "work" } }, {}, "assigned").called, true);
	assert.throws(() => callHandler(taskClose, "task.close", {}, {}, "sometimes"), /outside the value spec of task\.close/);
	assert.throws(() => callHandler(teamMax, "member.spawn", {}, {}, -1), /below the minimum 0/);
	assert.throws(() => callHandler(taskClose, "task.close", makeEvent("tool.call"), {}, "self"), /the event is for tool\.call/);
});

test("callHandler applies the kernel's effect rules: F-11, F-13, F-17, thrown and thenable results", () => {
	const ref = callHandler(echo, "tool.call", {}, {}, "refuse");
	assert.deepEqual([ref.outcome, ref.reason, ref.refusal], ["refuse", "no", { effect: "refuse", reason: "no" }]);
	const notify = callHandler(echo, "tool.call", {}, {}, "notify");
	assertNotifies(notify, ["manager"], "hi");
	assert.equal(notify.outcome, "allow");
	const deferred = callHandler(echo, "tool.call", {}, {}, "defer");
	assert.deepEqual(deferred.errors.map((e) => e.code), ["effect_not_accepted"]); // tool.call is not deferrable
	assert.equal(deferred.outcome, "allow");
	assertDefers(callHandler(echo, "task.close", {}, {}, "defer"), "manager");
	assert.match(callHandler(echo, "task.close", { actor: manager() }, {}, "defer").errors[0]!.message, /manager itself took/);
	const routed = callHandler(echo, "tool.call", {}, {}, "route");
	assert.deepEqual(routed.errors.map((e) => e.code), ["effect_not_accepted"]);
	const long = callHandler(echo, "tool.call", {}, {}, "long");
	assert.equal(long.reason!.length, RULE_TEXT_MAX_CHARS);
	assert.equal(long.notifications[0]!.text.length, RULE_TEXT_MAX_CHARS);
	assert.deepEqual(long.notifications[0]!.agents, ["m2"]);
	assert.deepEqual(callHandler(echo, "tool.call", {}, {}, "throw").errors, [{ code: "threw", message: "Error: boom" }]);
	assert.deepEqual(callHandler(echo, "tool.call", {}, {}, "promise").errors.map((e) => e.code), ["threw"]);
});

test("assertions fail with an AssertionError that shows the outcome", () => {
	const refused = callHandler(echo, "tool.call", {}, {}, "refuse");
	const allowed = callHandler(echo, "tool.call", {}, {}, "allow");
	assert.throws(() => assertAllows(refused), (e: unknown) => e instanceof AssertionError && /"outcome":"refuse"/.test(e.message));
	assert.throws(() => assertAllows(callHandler(echo, "tool.call", {}, {}, "throw")), AssertionError); // an error is not an allow
	assert.throws(() => assertAllows(callHandler(echo, "tool.call", {}, {}, "notify")), AssertionError);
	assert.throws(() => assertRefuses(allowed), AssertionError);
	assert.throws(() => assertRefuses(refused, "yes"), AssertionError);
	assert.throws(() => assertRefuses(refused, /yes/), AssertionError);
	assert.throws(() => assertDefers(refused), AssertionError);
	assert.throws(() => assertDefers(callHandler(echo, "task.close", {}, {}, "defer"), "m2"), AssertionError);
	assert.throws(() => assertNotifies(allowed), AssertionError);
	assert.throws(() => assertNotifies(callHandler(echo, "tool.call", {}, {}, "notify"), ["m9"]), AssertionError);
	assert.throws(() => assertRoutes(allowed), AssertionError);
	assert.throws(() => assertNoErrors(callHandler(echo, "tool.call", {}, {}, "throw")), AssertionError);
	assertNoErrors(refused);
	assertAllows(allowed, "message");
});

test("assertNoOpDefault: passes for a no-op default, fails for a default that refuses", async () => {
	const verify = (await import(join(V900, "task.verify.ts"))).default as RuleFactory;
	assertNoOpDefault(verify, [{ hook: "task.close", event: { actor: member("m1"), task: "K1", owner: "m1" } }]);
	assertNoOpDefault(loadRuleFile(join(V900, "task.verify.ts")));
	assert.throws(() => assertNoOpDefault(managerEdits, [{ hook: "tool.call", event: { actor: manager(), tool: "write" } }]), /the default must allow tool\.call/);
});

test("valuesOf, describeValue and resolveValue", () => {
	assert.deepEqual(valuesOf(taskClose), ["self", "evidence", "manager"]);
	assert.deepEqual(valuesOf(managerEdits), [true, false]);
	assert.deepEqual(valuesOf(teamMax), [0, 6, null]);
	assert.equal(describeValue(taskClose, "evidence"), "Closing: a task closes only with evidence: the commands run to check the work and what they printed.");
	assert.equal(describeValue(teamMax, null), "Team size: any number of members may be started.");
	assert.equal(describeValue(loadRuleFile(join(V900, "team.max.ts")), 4), "Team size: no more than 4 members are started in the trial.");
	assert.throws(() => describeValue(taskClose, "never"), /outside the value spec/);
	const rb = makeState().rulebook;
	assert.equal(resolveValue(taskClose, makeEvent("task.close"), rb), "self");
	assert.equal(resolveValue(threadNotify, makeEvent("message.route", { thread: { id: "T1", type: "general" } }), rb), "mentions");
	assert.equal(resolveValue(threadNotify, makeEvent("message.route"), rb), undefined);
});

test("loadRule and loadRuleFile throw RuleLoadError naming the problem (and the file)", () => {
	assert.equal(loadRule(taskClose).key, "task.close");
	assert.equal(loadRule(taskClose), loadRule(taskClose));
	const bad: RuleFactory = (e) => ({ ...taskClose(e), default: "sometimes" });
	assert.throws(() => loadRule(bad), (e: unknown) => e instanceof RuleLoadError && e.key === "task.close" && /default "sometimes" is not in the value spec/.test(e.message));
	assert.throws(() => loadRule((() => { throw new Error("nope"); }) as RuleFactory), (e: unknown) => e instanceof RuleLoadError && /the factory threw: Error: nope/.test(e.message));
	const file = join(TMP, "wrong.name.ts");
	writeFileSync(file, 'const rule = ({ allow }) => ({ key: "right.name", scope: ["forum"], enforcement: "prevented", value: { kind: "bool" }, default: false, describe: () => "X.", on: {} });\nexport default rule;\n');
	assert.throws(() => loadRuleFile(file), (e: unknown) => e instanceof RuleLoadError && e.file === file && e.message.startsWith(`${file}: key "right.name" does not match`));
	assert.throws(() => loadRuleFile(join(TMP, "missing.ts")), (e: unknown) => e instanceof RuleLoadError && /cannot read the rule file/.test(e.message));
	const loaded = loadRuleFile(new URL(`file://${join(V900, "task.close.ts")}`));
	assert.equal(loaded.key, "task.close");
	assert.ok(Object.isFrozen(loaded));
	// A sandboxed handler called directly returns its effects as plain data.
	assert.deepEqual(loaded.on["task.close"]!(makeEvent("task.close", { actor: member("m2"), owner: "m1" }), makeState(), "self"), [{ effect: "refuse", reason: "Only the task's owner or the manager can close it." }]);
});

test("level 2: call, calls and say build actions; runScriptedTrial refuses a folder that is not a version", async () => {
	assert.deepEqual(call("wait", { timeout_sec: 60 }), { calls: [{ tool: "wait", input: { timeout_sec: 60 } }] });
	assert.deepEqual(call("ls"), { calls: [{ tool: "ls", input: {} }] });
	assert.deepEqual(calls({ tool: "a", input: {} }, { tool: "b", input: { x: 1 } }), { calls: [{ tool: "a", input: {} }, { tool: "b", input: { x: 1 } }] });
	assert.deepEqual(say("Done."), { text: "Done." });
	await assert.rejects(runScriptedTrial({ versionDir: TMP, manager: () => say("x") }), /is not a version folder/);
});

test("level 2 (W4.18): runScriptedTrial reaches the trial only through a dynamic import with a run-time-computed specifier", async () => {
	// The lints (lint.test.ts: testing.ts's closure, the rule machinery) read literal specifiers only; this test pins
	// that testing.ts names neither faux.ts nor trial.ts literally and that the computed specifier loads the machinery.
	const { importsOf, importClosure, importGraph } = await import("./lint-lib.ts");
	const literal = importsOf("testing.ts").map((e) => e.target);
	assert.ok(!literal.includes("faux.ts") && !literal.includes("trial.ts"), literal.join(", "));
	const closure = importClosure("testing.ts", importGraph());
	for (const f of ["faux.ts", "trial.ts", "agents.ts", "hooks.ts"]) assert.ok(!closure.has(f), `${f} is in testing.ts's static closure`);
	const src = (await import("node:fs")).readFileSync(join(HERE, "..", "src", "testing.ts"), "utf8");
	assert.match(src, /await import\(scriptedTrialModule\(\)\)/, "runScriptedTrial imports the computed specifier");
	const spec = scriptedTrialModule();
	assert.equal(fileURLToPath(spec), join(HERE, "..", "src", "faux.ts"));
	const machinery = (await import(spec)) as { runFauxTrial?: unknown };
	assert.equal(typeof machinery.runFauxTrial, "function");
});
