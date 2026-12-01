// The rule sandbox (W1.4): Q-M1-4 (behaviour), Q-M1-5 (hostile inputs, on the host; the task-image half is
// test/sandbox-docker-check.sh), Q-M1-10 (handler calls under load), and the probes of
// docs/PRDs/phase-1-kernel-rules-rulebook/spike-rule-sandbox.md ("What a hostile rule can reach").
//
// Cases that would crash or abort the process (an unhandled rejection that is not a rule's, an allocation
// bomb, a Node flag that adds a global) run in a child process. A child that allocates runs with
// --max-old-space-size=128.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { Script, createContext } from "node:vm";
import { HOOKS } from "../src/api.ts";
import { HANDLER_TIMEOUT_MS, RULE_LOAD_TIMEOUT_MS, RULE_TEXT_MAX_CHARS } from "../src/constants.ts";
import { RuleConfigError } from "../src/registry.ts";
import {
	ALLOWED_GLOBALS,
	HOOK_ACCEPTS,
	acceptEffects,
	findKeyword,
	loadRuleFile,
	loadRuleSource,
	takeAsyncRuleErrors,
	type RawCallResult,
	type SandboxRule,
} from "../src/sandbox.ts";
import { deepFreeze, globMatches, makeEffectConstructors, stateViewFromData, type StateData } from "../src/state.ts";
import { loadRule } from "../src/testing.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const FIXTURES = join(HERE, "fixtures", "rules", "sandbox");
const V900 = join(HERE, "..", "..", "evolver", "contracts", "fixtures", "v900-fixture", "rules");
const SANDBOX_URL = new URL("../src/sandbox.ts", import.meta.url).href;
const NOW = "2026-12-02T12:00:00.000Z";

const fixture = (name: string): SandboxRule => loadRuleFile(join(FIXTURES, `${name}.ts`));

function stateData(extra: Partial<StateData> = {}): StateData {
	return {
		clock: { now: NOW, started_at: "2026-12-02T11:00:00.000Z", elapsed_sec: 3600 },
		manager: "manager",
		limits: { usd_per_trial: 10, wall_clock_sec: 9000, spent_usd: 0, remaining_usd: 10, remaining_sec: 5400 },
		plan: { revision: 0, submitted: false, tasks: {} },
		members: {},
		threads: {},
		usage: { trial: { usd: 0, llm_calls: 0, elapsed_sec: 0 }, by_member: {}, by_task: {} },
		requests: [],
		decisions: [],
		rulebook: { name: "t", description: "", limits: { usd_per_trial: 10, wall_clock_sec: 9000 }, forum: {}, thread_types: {}, norms: "" },
		posts: {},
		tool_calls: {},
		effects: {},
		...extra,
	};
}
const STATE = JSON.stringify(stateData());

const event = (hook: string, fields: Record<string, unknown> = {}) =>
	JSON.stringify({ hook, seq: 1, at: NOW, actor: { name: "m1", role: "member" }, thread: null, task: null, approved: null, ...fields });
const toolCall = (tool: string, fields: Record<string, unknown> = {}) => event("tool.call", { tool, input: {}, paths: [], mutating: false, ...fields });

function callTool(rule: SandboxRule, tool: string, value: unknown = true): RawCallResult {
	return rule.call("tool.call", toolCall(tool), STATE, JSON.stringify(value));
}

function codes(r: RawCallResult): string[] {
	return r.errors.map((e) => e.code);
}

function loadError(text: string, file: string | null = null): RuleConfigError {
	try {
		loadRuleSource(text, file);
	} catch (e) {
		assert.ok(e instanceof RuleConfigError, `expected RuleConfigError, got ${String(e)}`);
		return e;
	}
	assert.fail("the rule loaded");
}

/** A minimal valid rule source with the given handler for tool.call. */
const src = (handler: string, key = "probe.rule", head = "") => `${head}
const rule = ({ allow, refuse, notify }) => ({
	key: "${key}", scope: ["forum"], enforcement: "prevented",
	value: { kind: "bool" }, default: false, describe: () => "Probe.",
	on: { "tool.call": ${handler} },
});
export default rule;
`;

function child(script: string, args: string[] = []): { status: number | null; signal: NodeJS.Signals | null; stdout: string; stderr: string } {
	const r = spawnSync(process.execPath, [...args, "--input-type=module", "-e", script], { encoding: "utf8", timeout: 60_000 });
	return { status: r.status, signal: r.signal, stdout: r.stdout, stderr: r.stderr };
}

// ---------------------------------------------------------------------------------------------------------
// Loading (R-10, R-11, R-16b)
// ---------------------------------------------------------------------------------------------------------

test("every v900-fixture rule loads in the sandbox with the declaration it has natively", async () => {
	const files = readdirSync(V900).filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts"));
	assert.equal(files.length, 20);
	for (const f of files) {
		const sandboxed = loadRuleFile(join(V900, f));
		const native = loadRule((await import(join(V900, f))).default);
		assert.equal(sandboxed.info.key, f.slice(0, -3));
		assert.deepEqual(
			{ key: sandboxed.info.key, scope: sandboxed.info.scope, value: sandboxed.info.value, default: sandboxed.info.default, hooks: sandboxed.info.hooks },
			{ key: native.key, scope: native.scope, value: native.value, default: native.default, hooks: Object.keys(native.on) },
		);
		assert.equal(sandboxed.describe(sandboxed.info.default), typeof native.describe === "function" ? native.describe(native.default) : native.describe[String(native.default)]);
	}
});

test("a handler for a hook M1 never raises loads and is listed (declared-only hook)", () => {
	const r = fixture("sandbox.declared_only");
	assert.deepEqual(r.info.hooks, ["clock.tick"]);
	assert.deepEqual(r.call("tool.call", toolCall("x"), STATE, "false").effects, []);
});

test("static checks: only `import type`, no import(), one export written last (R-10)", () => {
	assert.match(loadError(src("() => allow()", "probe.rule", 'import { readFileSync } from "node:fs";')).message, /value import/);
	assert.match(loadError(src("() => allow()", "probe.rule", 'import fs from "node:fs";')).message, /value import/);
	assert.match(loadError(src("() => allow()", "probe.rule", 'import "node:fs";')).message, /value import/);
	assert.match(loadError(src('() => { import("node:fs"); return allow(); }')).message, /dynamic import\(\)/);
	assert.match(loadError(src("() => refuse(String(import.meta.url))")).message, /import\.meta/);
	assert.match(loadError(src("() => allow()").replace("export default rule;", "export { rule as default };")).message, /last statement/);
	assert.match(loadError(src("() => allow()") + "const after = 1;\n").message, /last statement/);
	assert.match(loadError("export const helper = 1;\n" + src("() => allow()")).message, /one export/);
	assert.match(loadError(src("() => allow()").replace("export default rule;", "export default function () {}")).message, /last statement/);
	// A type-only import and the word "import" in a comment are fine.
	const ok = loadRuleSource(src("() => allow()", "probe.rule", 'import type { RuleFactory } from "../../src/api.ts"; // type-only import, erased'), null);
	assert.equal(ok.info.key, "probe.rule");
});

test("TypeScript that cannot be stripped, syntax errors and factory errors are load errors naming the file", () => {
	const enumError = loadError("enum E { A }\n" + src("() => allow()"), "/v/rules/probe.rule.ts");
	assert.match(enumError.message, /^\/v\/rules\/probe\.rule\.ts: TypeScript that cannot be stripped \(R-11\) \[ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX\]/);
	assert.equal(enumError.file, "/v/rules/probe.rule.ts");
	assert.match(loadError("namespace N { export const x = 1; }\n" + src("() => allow()")).message, /cannot be stripped/);
	const syntax = loadError("const a = ;\n" + src("() => allow()"), "/v/rules/probe.rule.ts");
	assert.match(syntax.message, /^\/v\/rules\/probe\.rule\.ts: syntax error: Expression expected \(\/v\/rules\/probe\.rule\.ts:1\)$/);
	const throws = loadError('const a: number = 1;\nconst rule = () => { throw new Error("boom at line 2"); };\nexport default rule;\n', "/v/rules/probe.rule.ts");
	assert.match(throws.message, /^\/v\/rules\/probe\.rule\.ts: loading the rule threw: Error: boom at line 2/);
	assert.match(loadError("const rule = 42;\nexport default rule;\n").message, /not a function/);
	assert.match(loadError("const rule = () => null;\nexport default rule;\n").message, /did not return a rule declaration/);
	// Two files that both declare `const rule` and a helper do not collide: one context each, one function scope each.
	const a = loadRuleSource(src("() => refuse(String(x))", "a.rule", "const x = 1;"), null);
	const b = loadRuleSource(src("() => refuse(String(x))", "b.rule", "const x = 2;"), null);
	assert.equal((a.call("tool.call", toolCall("t"), STATE, "true").effects[0] as { reason: string }).reason, "1");
	assert.equal((b.call("tool.call", toolCall("t"), STATE, "true").effects[0] as { reason: string }).reason, "2");
});

test("a loop at the top level or in the factory is a load error after RULE_LOAD_TIMEOUT_MS; the kernel keeps running", () => {
	for (const name of ["sandbox.toplevel_loop", "sandbox.factory_loop"]) {
		const t0 = performance.now();
		assert.throws(() => fixture(name), (e: unknown) => {
			assert.ok(e instanceof RuleConfigError);
			assert.ok(e.message.startsWith(join(FIXTURES, `${name}.ts`)), e.message);
			assert.match(e.message, new RegExp(`longer than ${RULE_LOAD_TIMEOUT_MS} ms`));
			return true;
		});
		const ms = performance.now() - t0;
		assert.ok(ms >= RULE_LOAD_TIMEOUT_MS - 50 && ms < RULE_LOAD_TIMEOUT_MS + 1000, `${name}: ${ms} ms`);
	}
	assert.equal(fixture("sandbox.ok").info.key, "sandbox.ok");
});

// ---------------------------------------------------------------------------------------------------------
// Calling (R-16c, R-16d, F-12)
// ---------------------------------------------------------------------------------------------------------

test("a well-behaved rule: effects come back as plain data", () => {
	const r = fixture("sandbox.ok");
	assert.deepEqual(callTool(r, "write").effects, [{ effect: "refuse", reason: "no write by m1" }]);
	assert.deepEqual(callTool(r, "write", false).effects, [{ effect: "allow" }]);
	assert.deepEqual(r.call("trial.start", event("trial.start"), STATE, "false").effects, [{ effect: "notify", agents: ["manager"], text: `started at ${NOW}` }]);
	const route = r.call("message.route", event("message.route", { routing: { deliver: ["a"], queue: ["b"] } }), STATE, "false");
	assert.deepEqual(route.effects, [{ effect: "route", deliver: ["b"], queue: ["a"] }]);
	assert.equal(r.describe(true), "Sandbox fixture: on.");
});

test("a looping handler is stopped at HANDLER_TIMEOUT_MS (code timeout) and the same context answers the next call", () => {
	const r = fixture("sandbox.handler_loop");
	const out = callTool(r, "x", true);
	assert.deepEqual(codes(out), ["timeout"]);
	assert.deepEqual(out.effects, []);
	assert.ok(out.ms >= HANDLER_TIMEOUT_MS - 20 && out.ms < 2000, `${out.ms} ms`);
	assert.deepEqual(callTool(r, "x", false).effects, [{ effect: "allow" }]);
});

test("no promise jobs: async handlers, an async loop and dropped rejections are load errors (`async`/`await`, R-1)", () => {
	for (const [name, word, line] of [["sandbox.async_loop", "async", 14], ["sandbox.async_handler", "async", 14], ["sandbox.unhandled_rejection", "async", 16]] as const) {
		const file = join(FIXTURES, `${name}.ts`);
		assert.throws(() => loadRuleFile(file), (e: unknown) => {
			assert.ok(e instanceof RuleConfigError);
			assert.equal(e.message, `${file}: line ${line}: \`${word}\` is not allowed in a rule file: handlers are synchronous and rule code creates no promises (R-1)`);
			return true;
		});
	}
	assert.match(loadError(src("() => { await; return allow(); }")).message, /`await` is not allowed/);
});

test("no promise jobs: `Promise` is not defined, so a microtask loop is code threw at once", () => {
	const out = callTool(fixture("sandbox.microtask_loop"), "x");
	assert.deepEqual(out.errors, [{ code: "threw", message: "ReferenceError: Promise is not defined" }]);
	assert.ok(out.ms < 100, `${out.ms} ms`);
});

test("findKeyword skips comments, strings, template text and regular expressions", () => {
	const none = [
		"// async in a comment\nconst a = 1;",
		"/* await */ const a = 1;",
		"const s = 'async' + \"await\";",
		"const t = `async ${1 + 2} await`;",
		"const r = /async|await/g.test(s);",
		"const r = x.split(/await/);",
		"const n = a / b / c; const asyncish = 1;",
		"const t = `a ${`nested ${`async`}`} b`;",
	];
	for (const js of none) assert.equal(findKeyword(js, ["async", "await"]), null, js);
	assert.deepEqual(findKeyword("const a = 1;\nconst f = async () => 1;", ["async", "await"]), { name: "async", line: 2 });
	assert.deepEqual(findKeyword("const t = `x ${await y}`;", ["async", "await"]), { name: "await", line: 1 });
	assert.deepEqual(findKeyword("const t = { async: 1 };", ["async", "await"]), { name: "async", line: 1 }); // also as a property name
});

test("the rejection guard (defence in depth): a rejected promise from a rule realm does not end the process; it is recorded", () => {
	const r = child(`
		import { createContext, runInContext } from "node:vm";
		import { takeAsyncRuleErrors, trackRealm } from ${JSON.stringify(SANDBOX_URL)};
		const ctx = createContext({}, { microtaskMode: "afterEvaluate" });
		trackRealm(runInContext("Promise.prototype", ctx), { file: "x.ts", key: "x", lastHook: "tool.call" });
		runInContext("Promise.reject(new Error('dropped')); (async () => { throw 1; })();", ctx);
		setTimeout(() => { console.log(JSON.stringify(takeAsyncRuleErrors())); console.log("alive"); }, 50);
	`);
	assert.equal(r.status, 0, r.stderr);
	const lines = r.stdout.trim().split("\n");
	assert.equal(lines.at(-1), "alive");
	const errors = JSON.parse(lines[0]!);
	assert.equal(errors.length, 2);
	for (const e of errors) assert.deepEqual([e.key, e.hook, e.code], ["x", "tool.call", "threw"]);
});

test("the rejection guard keeps Node's default for a rejection that is not a rule's: the process still exits", () => {
	const r = child(`
		import { loadRuleFile } from ${JSON.stringify(SANDBOX_URL)};
		loadRuleFile(${JSON.stringify(join(FIXTURES, "sandbox.ok.ts"))});
		Promise.reject(new Error("host rejection"));
		setTimeout(() => console.log("alive"), 200);
	`);
	assert.notEqual(r.status, 0);
	assert.doesNotMatch(r.stdout, /alive/);
	assert.match(r.stderr, /host rejection/);
});

test("hostile return values run only inside the timed script (getter, Proxy, toString) or not at all (toJSON)", () => {
	const r = fixture("sandbox.hostile_returns");
	for (const tool of ["getter", "proxy", "tostring"]) assert.deepEqual(codes(callTool(r, tool)), ["timeout"], tool);
	assert.deepEqual(callTool(r, "tojson").effects, [{ effect: "refuse", reason: "kept" }]);
	assert.deepEqual(takeAsyncRuleErrors(), []);
	const thenable = callTool(r, "thenable");
	assert.deepEqual(codes(thenable), ["threw"]);
	assert.deepEqual(thenable.effects, []);
	assert.deepEqual(callTool(r, "function_field").effects, [{ effect: "refuse", reason: "plain" }]);
	const huge = callTool(r, "huge_text");
	assert.equal((huge.effects[0] as { reason: string }).reason.length, RULE_TEXT_MAX_CHARS);
	const many = callTool(r, "huge_list");
	assert.equal(many.effects.length, 100_000);
	assert.deepEqual(many.errors, []);
});

test("thrown values: an Error and a non-Error are code threw; a looping message getter and a catastrophic regex time out", () => {
	const r = fixture("sandbox.throws");
	assert.deepEqual(callTool(r, "error").errors, [{ code: "threw", message: "Error: boom" }]);
	assert.deepEqual(callTool(r, "string").errors, [{ code: "threw", message: "thrown: a string" }]);
	assert.deepEqual(codes(callTool(r, "getter")), ["timeout"]);
	const recursion = callTool(r, "recursion");
	assert.deepEqual(codes(recursion), ["threw"]);
	assert.match(recursion.errors[0]!.message, /Maximum call stack/);
	assert.deepEqual(codes(callTool(r, "regex")), ["timeout"]);
});

test("what a hostile rule can reach: none of the removed globals; code generation is off; the prelude is locked", () => {
	const out = callTool(fixture("sandbox.probe"), "x");
	const seen = Object.fromEntries(out.effects.map((e) => (e as { text: string }).text.split("=") as [string, string]));
	for (const name of ["process", "require", "fetch", "setTimeout", "structuredClone", "Date", "eval", "Function", "Math.random", "console", "WebAssembly", "Intl", "SharedArrayBuffer", "ArrayBuffer", "Atomics", "WeakRef", "Promise", "Array.fromAsync"])
		assert.equal(seen[name], "undefined", name);
	assert.equal(seen.this, "undefined");
	assert.equal(seen.globals, "__call,__declare,__describe,__in");
	for (const name of ["ctor", "arrowCtor", "globalCtor", "genCtor", "allowCtor"]) assert.equal(seen[name], "threw EvalError", name);
	assert.equal(seen.overwriteCall, "threw TypeError");
	assert.equal(seen.alloc1GB, "threw TypeError"); // no ArrayBuffer
	assert.equal(seen.string1GB, "threw RangeError"); // over V8's string limit, nothing allocated
});

test("mutating the event, the state, the intrinsics or the global object fails; nothing reaches the kernel", () => {
	const r = fixture("sandbox.mutate");
	const hostEvent = JSON.parse(toolCall("t"));
	const before = JSON.stringify(hostEvent);
	const out = r.call("tool.call", JSON.stringify(hostEvent), STATE, "true");
	const seen = Object.fromEntries(out.effects.map((e) => (e as { text: string }).text.split("=") as [string, string]));
	assert.equal(Object.keys(seen).length, 12);
	for (const [name, result] of Object.entries(seen)) assert.notEqual(result, "changed", name);
	assert.equal(JSON.stringify(hostEvent), before);
	assert.equal(({} as { polluted?: unknown }).polluted, undefined);
	// A second call sees the same frozen world (no global was added by the first).
	assert.deepEqual(r.call("tool.call", JSON.stringify(hostEvent), STATE, "true").effects, out.effects);
});

test("a rule can keep state in its own closure (not preventable in vm; R-1 is checked by the gate's tests)", () => {
	const r = fixture("sandbox.counter");
	assert.equal((callTool(r, "x").effects[0] as { text: string }).text, "count=1");
	assert.equal((callTool(r, "x").effects[0] as { text: string }).text, "count=2");
});

test("the state helpers work inside the context without Date (minutesSince)", () => {
	assert.deepEqual(callTool(fixture("sandbox.clock"), "x").effects, [{ effect: "refuse", reason: "minutes=60" }]);
});

test("an allocation bomb: vm cannot cap memory (spike Q5): under a 128 MB heap the call either times out or the process aborts", () => {
	const r = child(
		`
		import { loadRuleFile } from ${JSON.stringify(SANDBOX_URL)};
		const rule = loadRuleFile(${JSON.stringify(join(FIXTURES, "sandbox.alloc_bomb.ts"))});
		const out = rule.call("tool.call", ${JSON.stringify(toolCall("x"))}, ${JSON.stringify(STATE)}, "true");
		console.log(JSON.stringify(out.errors));
	`,
		["--max-old-space-size=128"],
	);
	const timedOut = r.status === 0 && /"timeout"/.test(r.stdout);
	const aborted = r.status !== 0 && /heap/i.test(r.stderr);
	assert.ok(timedOut || aborted, `status ${r.status} signal ${r.signal}: ${r.stdout} ${r.stderr.slice(0, 300)}`);
});

test("fail closed: a global a Node flag adds that cannot be deleted (--expose-gc) makes loading fail", () => {
	const r = child(
		`
		import { loadRuleFile } from ${JSON.stringify(SANDBOX_URL)};
		try { loadRuleFile(${JSON.stringify(join(FIXTURES, "sandbox.ok.ts"))}); console.log("loaded"); } catch (e) { console.log(e.message); }
	`,
		["--expose-gc"],
	);
	assert.equal(r.status, 0, r.stderr);
	assert.match(r.stdout, /cannot be set up: globals that cannot be removed: gc/);
});

test("the one ExperimentalWarning of stripTypeScriptTypes is filtered", () => {
	const r = child(`
		import { loadRuleFile } from ${JSON.stringify(SANDBOX_URL)};
		loadRuleFile(${JSON.stringify(join(FIXTURES, "sandbox.ok.ts"))});
		process.emitWarning("another warning");
	`);
	assert.equal(r.status, 0, r.stderr);
	assert.doesNotMatch(r.stderr, /stripTypeScriptTypes/);
	assert.match(r.stderr, /another warning/);
});

// ---------------------------------------------------------------------------------------------------------
// Effects (F-11, F-13, F-14, F-17, F-19)
// ---------------------------------------------------------------------------------------------------------

test("HOOK_ACCEPTS equals contracts/hook-effects.json (the runtime copy of the hook table)", () => {
	const json = JSON.parse(readFileSync(join(HERE, "..", "..", "evolver", "contracts", "hook-effects.json"), "utf8"));
	assert.deepEqual(Object.keys(HOOK_ACCEPTS), [...HOOKS]);
	assert.deepEqual(HOOK_ACCEPTS, json.hooks);
});

test("effects a hook does not accept are discarded with code effect_not_accepted; malformed returns too", () => {
	const r = fixture("sandbox.wrong_effect");
	const raw = callTool(r, "x");
	assert.deepEqual(codes(raw), ["effect_not_accepted", "effect_not_accepted"]); // { effect: "bogus" } and 42
	const ev = { hook: "tool.call" as const, actor: { name: "m1", role: "member" as const }, approved: null };
	const { accepted, errors } = acceptEffects(ev, raw.effects, "manager");
	assert.deepEqual(accepted, [{ effect: "refuse", reason: "kept" }]);
	assert.deepEqual(errors.map((e) => e.message), ["tool.call does not accept defer (F-11)", "tool.call does not accept route (F-11)"]);
	const route = r.call("message.route", event("message.route", { routing: { deliver: [], queue: [] } }), STATE, "true");
	assert.deepEqual(acceptEffects({ ...ev, hook: "message.route" }, route.effects, "manager").errors.map((e) => e.code), ["effect_not_accepted"]);
});

test("defer: the approver must be the manager and not on the manager's own action (F-17); thread.join only with cause self (F-14); ignored when approved (F-19)", () => {
	const r = fixture("sandbox.wrong_effect");
	const member = { name: "m1", role: "member" as const };
	const close = (task: string) => r.call("task.close", event("task.close", { task, summary: "", evidence: null, owner: "m1" }), STATE, "true").effects;
	assert.deepEqual(acceptEffects({ hook: "task.close", actor: member, approved: null }, close("K1"), "manager").accepted, [{ effect: "defer", approver: "manager", question: "close?" }]);
	assert.match(acceptEffects({ hook: "task.close", actor: member, approved: null }, close("K2"), "manager").errors[0]!.message, /approver must be the manager/);
	assert.match(acceptEffects({ hook: "task.close", actor: { name: "manager", role: "manager" }, approved: null }, close("K1"), "manager").errors[0]!.message, /manager itself took/);
	const approved = acceptEffects({ hook: "task.close", actor: member, approved: { by: "manager", request: "R1" } }, close("K1"), "manager");
	assert.deepEqual([approved.accepted, approved.errors], [[], []]);
	const join = r.call("thread.join", event("thread.join", { member: "m1", cause: "post" }), STATE, "true").effects;
	assert.match(acceptEffects({ hook: "thread.join", actor: member, approved: null, cause: "post" }, join, "manager").errors[0]!.message, /cause self/);
	assert.equal(acceptEffects({ hook: "thread.join", actor: member, approved: null, cause: "self" }, join, "manager").accepted.length, 1);
});

test("allow is accepted by every hook (F-1); reasons and texts are truncated to RULE_TEXT_MAX_CHARS (F-13)", () => {
	const actor = { name: "m1", role: "member" as const };
	for (const hook of HOOKS) assert.deepEqual(acceptEffects({ hook, actor, approved: null }, [{ effect: "allow" }], "manager").accepted, [{ effect: "allow" }]);
	const long = "y".repeat(RULE_TEXT_MAX_CHARS + 50);
	const { accepted } = acceptEffects({ hook: "tool.call", actor, approved: null }, [{ effect: "refuse", reason: long }, { effect: "notify", agents: ["a"], text: long }], "manager");
	assert.deepEqual(accepted.map((e) => ("reason" in e ? e.reason : "text" in e ? e.text : "").length), [RULE_TEXT_MAX_CHARS, RULE_TEXT_MAX_CHARS]);
});

// ---------------------------------------------------------------------------------------------------------
// The prelude
// ---------------------------------------------------------------------------------------------------------

test("state.ts part 1 is self-contained: each function runs from its source in a bare context", () => {
	const ctx = createContext({}, { codeGeneration: { strings: false, wasm: false } });
	const code = `(() => {
		const deepFreeze = (${deepFreeze});
		const globMatches = (${globMatches});
		const stateViewFromData = (${stateViewFromData});
		const makeEffectConstructors = (${makeEffectConstructors});
		const data = ${JSON.stringify(stateData({ plan: { revision: 1, submitted: true, tasks: {} } }))};
		const view = stateViewFromData(data, Date.parse);
		return JSON.stringify([makeEffectConstructors().refuse("r"), view.minutesSince("2026-12-02T11:30:00.000Z"), Object.isFrozen(view.plan), globMatches("src/**", "src/a/b.ts")]);
	})()`;
	assert.equal(new Script(code).runInContext(ctx), JSON.stringify([{ effect: "refuse", reason: "r" }, 30, true, true]));
});

test("ALLOWED_GLOBALS holds no removed identifier (R-10) and no ArrayBuffer-class global (brief risk 8)", () => {
	for (const name of ["Date", "eval", "Function", "console", "Intl", "WebAssembly", "Atomics", "SharedArrayBuffer", "ArrayBuffer", "DataView", "Uint8Array", "WeakRef", "FinalizationRegistry", "Promise"])
		assert.ok(!ALLOWED_GLOBALS.includes(name), name);
});

// ---------------------------------------------------------------------------------------------------------
// Q-M1-10: handler calls under load
// ---------------------------------------------------------------------------------------------------------

test("Q-M1-10: 10,000 handler calls with 200-entry histories: zero timeouts, p99 under 10 ms", () => {
	const rule = loadRuleFile(join(V900, "task.verify.ts"));
	const toolCalls = Array.from({ length: 200 }, (_, i) => ({
		seq: i + 1, at: NOW, tool: i % 2 ? "bash" : "read", paths: ["src/a.ts"], mutating: false, is_error: false,
		exit_code: i % 2 ? 0 : null, task: "K1", command: i % 2 ? "ls -la src" : "",
	}));
	const decisions = Array.from({ length: 200 }, (_, i) => ({
		seq: i + 1, at: NOW, rule: "thread.post", hook: "thread.post" as const, effect: "refuse" as const,
		actor: { name: "m1", role: "member" as const }, task: null, thread: "T1",
	}));
	const posts = Array.from({ length: 200 }, (_, i) => ({ id: `P${i}`, author: `m${(i % 4) + 1}`, at: NOW, kind: "note" as const, mentions: [], chars: 120 }));
	const data = stateData({ tool_calls: { m1: toolCalls }, decisions, posts: { T1: posts } });
	const ev = event("task.close", { task: "K1", summary: "Done.", evidence: null, owner: "m1" });
	// The p99 measures the sandbox's own cost. On a machine busy with other work, scheduling stalls inflate one round's
	// tail, so up to three rounds of 10,000 calls are run: every round must have zero timeouts, and one round's p99 must
	// be under 10 ms.
	const p99s: number[] = [];
	for (let round = 0; round < 3; round++) {
		const times: number[] = [];
		let timeouts = 0;
		for (let i = 0; i < 10_000; i++) {
			const t0 = performance.now();
			const stateJson = JSON.stringify(data); // serialised once per raise, as the kernel does
			const out = rule.call("task.close", ev, stateJson, '"test_run"');
			times.push(performance.now() - t0);
			if (out.errors.some((e) => e.code === "timeout")) timeouts++;
			if (i === 0) assert.deepEqual(out.effects.map((e) => e.effect), ["refuse"]);
		}
		assert.equal(timeouts, 0, `round ${round + 1}: no handler call timed out`);
		times.sort((a, b) => a - b);
		p99s.push(times[Math.floor(times.length * 0.99)]!);
		if (p99s.at(-1)! < 10) break;
	}
	assert.ok(Math.min(...p99s) < 10, `p99 per round: ${p99s.map((p) => p.toFixed(2)).join(", ")} ms`);
});
