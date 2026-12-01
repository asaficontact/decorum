// The rule sandbox (P1 03 R-10, R-11, R-16b to R-16e, F-11 to F-13; spike-rule-sandbox.md).
//
// Each rule file is loaded as text into its own `node:vm` context and every handler call runs as a timed
// script inside that context. The design follows the M1 spike:
//
// - Loading (R-16b). Strip the types (`stripTypeScriptTypes`, strip mode, so positions are kept), check that
//   the file has no value import and that its only export is the final `export default <name>;`, rewrite that
//   statement to `return <name>;` inside a strict function wrapper that opens on line 1 (error line numbers
//   match the .ts file), and evaluate `__declare(<wrapper>)` under RULE_LOAD_TIMEOUT_MS: the top-level code
//   and the factory call both run in that one timed script, so a loop in either is a load error.
// - The context. `vm.createContext(DONT_CONTEXTIFY, { codeGeneration: { strings: false, wasm: false },
//   microtaskMode: "afterEvaluate" })`. The prelude (effect constructors, deep-freeze and the state view with
//   its S-11 helpers, all built from state.ts source, plus the `__declare`/`__call`/`__describe` entry points)
//   runs first; then `Error.stackTraceLimit` is set to 0 (a rule sees no stack frame, so no host path), every
//   global not on ALLOWED_GLOBALS is deleted (fail closed: a global that cannot be deleted, e.g. `gc` under
//   --expose-gc, makes the load fail), `Math.random` is deleted, every intrinsic a rule can reach is frozen
//   (Function.prototype, the global object's prototype and the iterator prototypes included; a test walks
//   everything reachable) and the global object is made non-extensible with every binding read-only. So rule
//   code can neither tamper with built-ins nor keep state in globals. It CAN keep state in its own closure (a
//   top-level `let` its handler updates persists from call to call). vm cannot prevent that and the spec
//   accepts it: R-1's "keeps no state of its own between calls" binds the rule author (review and the gate's
//   tests), and a context belongs to one rule, so such state never reaches the kernel or another rule.
// - Calling (R-16c). The host writes `{hook, event, state, value}` as ONE JSON STRING into the context slot
//   `__in` and runs the precompiled `__call()` script with `timeout: HANDLER_TIMEOUT_MS`. Inside, the input
//   is parsed and deep-frozen, the handler runs, and its return value is normalised and serialised to JSON
//   inside the context, so getters, Proxies and `toJSON` run under the timeout. The host accepts only a
//   string back. No host object or function ever enters a context (a host function carries the host's
//   `Function`, which ignores the context's code-generation setting), and the host never calls a function or
//   reads a property of a value a rule built: errors are classified with `util.types` and own data
//   descriptors only.
// - No promises (R-16f; R-1: handlers are synchronous). Rule code cannot create a promise: the loader refuses
//   the keywords `async` and `await` and every `import` (so async functions and generators, `for await`,
//   dynamic `import()` and `import.meta`), reading the code with a tokenizer whose reading V8 confirms (see
//   "The static checks" below); `Promise` is not on the allow-list and `Array.fromAsync` is deleted. Note that
//   `import()` in a vm script with no `importModuleDynamically` still returns a (rejected) promise, so it must
//   be refused statically too. Reason: when async hooks or promise hooks are enabled in the process (node:test
//   enables them; AsyncLocalStorage on Node 22 too), a timeout that terminates a promise job inside the
//   context leaves Node's async-hook stack corrupted and Node aborts the whole process ("async hook stack has
//   become corrupted"), which `microtaskMode: "afterEvaluate"` alone does not prevent. With no promise there is
//   no promise job, no unhandled rejection and no such abort. The same pass refuses the identifiers R-10 lists
//   (FORBIDDEN_IDENTIFIERS and `Math.random`), so the author gets a clear load error naming the file.
// - Unhandled rejections (defence in depth, spike Q2). V8 tracks promise rejections per isolate, so a promise
//   a rule rejects and drops would reach Node's default `unhandledRejection` behaviour (exit the process). The
//   first rule context installs one process-level guard: a rejected promise from a rule's realm (recognised
//   by identity checks on its prototype chain against each context's Promise.prototype) is recorded as an
//   asynchronous rule error (`takeAsyncRuleErrors`, code `threw`, attributed to the rule and the hook it last
//   ran); any other rejection is rethrown, which keeps Node's default (unless another listener handles it).
//
// KNOWN LIMITATION (spike Q5, R-16e): `vm` cannot cap memory. A handler that allocates without bound is
// stopped at HANDLER_TIMEOUT_MS, but if the process runs out of heap first the whole kernel process aborts
// (the trial ends as a crash, exit 1). ArrayBuffer-class globals are removed so a single call cannot grab a
// large block outside the heap; memory exhaustion by a rule is not otherwise contained in phase 1.
//
// K-11: only hooks.ts imports this module in the kernel (and testing.ts, the rule-test harness).

import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { fileURLToPath } from "node:url";
import { types } from "node:util";
import { Script, constants as vmConstants, createContext, type Context } from "node:vm";
import type { Actor, Effect, EffectName, HookName, NotifyEffect, RefuseEffect, RuleValue } from "./api.ts";
import { HANDLER_TIMEOUT_MS, RULE_LOAD_TIMEOUT_MS, RULE_TEXT_MAX_CHARS } from "./constants.ts";
import { RuleConfigError, validateDeclaration, type RuleDeclaration, type RuleInfo } from "./registry.ts";
import { deepFreeze, globMatches, makeEffectConstructors, stateViewFromData } from "./state.ts";

// ---------------------------------------------------------------------------------------------------------
// Effects a hook accepts (F-11, F-14, F-17, F-19)
// ---------------------------------------------------------------------------------------------------------

/**
 * The runtime copy of the hook table's "Effects accepted" column (P1 03 section 2.2; api.ts HookAccepts;
 * contracts/hook-effects.json, compared by a test). `allow` is accepted by every hook whatever this says (F-1).
 */
export const HOOK_ACCEPTS: { readonly [H in HookName]: readonly EffectName[] } = {
	"trial.start": ["notify"],
	"trial.end": ["allow", "refuse", "notify"],
	"plan.submit": ["allow", "refuse", "notify"],
	"plan.amend": ["allow", "refuse", "defer", "notify"],
	"task.assign": ["allow", "refuse", "defer", "notify"],
	"task.start": ["allow", "refuse", "notify"],
	"task.close": ["allow", "refuse", "defer", "notify"],
	"member.spawn": ["allow", "refuse", "notify"],
	"member.resume": ["allow", "refuse", "notify"],
	"member.idle": ["notify"],
	"thread.create": ["allow", "refuse", "defer", "notify"],
	"thread.join": ["allow", "refuse", "defer", "notify"],
	"thread.read": ["allow", "refuse", "notify"],
	"thread.post": ["allow", "refuse", "notify"],
	"thread.close": ["allow", "refuse", "notify"],
	"message.route": ["route"],
	"tool.call": ["allow", "refuse", "notify"],
	"tool.result": ["notify"],
	"usage.update": ["notify"],
	"clock.tick": ["notify"],
};

/** A rule error code (F-11, F-12; trace.schema.json `ev_rule_error.code`). */
export type RuleErrorCode = "effect_not_accepted" | "threw" | "timeout";

/** Why a handler's return (or part of it) was discarded. Same shape as testing.ts `HandlerError`. */
export interface RuleFault {
	readonly code: RuleErrorCode;
	readonly message: string;
}

/** F-13: truncates a rule-authored text to RULE_TEXT_MAX_CHARS. */
export function truncateText(text: string): string {
	return text.length > RULE_TEXT_MAX_CHARS ? text.slice(0, RULE_TEXT_MAX_CHARS) : text;
}

/** The parts of an event that decide whether an effect is accepted. */
export interface AcceptContext {
	readonly hook: HookName;
	readonly actor: Actor;
	readonly approved: unknown;
	/** `thread.join` only. */
	readonly cause?: unknown;
}

/**
 * Splits one handler's normalised effects into the accepted ones and rule errors (F-11): an effect the hook
 * does not accept is discarded with code `effect_not_accepted`, never converted; `allow` is always accepted.
 * `defer` is accepted only on the deferrable hooks (F-14; `thread.join` with cause `self`), with the manager
 * as approver and not on the manager's own action (F-17); on an approved re-raise it is ignored (F-19).
 * Refuse reasons and notify texts are truncated (F-13).
 */
export function acceptEffects(
	event: AcceptContext,
	effects: readonly Effect[],
	manager: string,
): { readonly accepted: readonly Effect[]; readonly errors: readonly RuleFault[] } {
	const accepted: Effect[] = [];
	const errors: RuleFault[] = [];
	const hook = event.hook;
	const reject = (message: string) => errors.push({ code: "effect_not_accepted", message });
	for (const e of effects) {
		if (e.effect === "allow") {
			accepted.push(e);
			continue;
		}
		if (!HOOK_ACCEPTS[hook].includes(e.effect)) {
			reject(`${hook} does not accept ${e.effect} (F-11)`);
			continue;
		}
		switch (e.effect) {
			case "refuse":
				accepted.push({ effect: "refuse", reason: truncateText(e.reason) } satisfies RefuseEffect);
				break;
			case "notify":
				accepted.push({ effect: "notify", agents: e.agents, text: truncateText(e.text) } satisfies NotifyEffect);
				break;
			case "defer":
				if (event.approved !== null && event.approved !== undefined) break; // F-19: ignored on the approved pass
				if (hook === "thread.join" && event.cause !== "self") reject(`thread.join accepts defer only with cause self, not ${String(event.cause)} (F-14)`);
				else if (e.approver !== manager) reject(`defer to ${e.approver}: the approver must be the manager (${manager}) (F-17)`);
				else if (event.actor.name === manager || event.actor.role === "manager") reject("defer on an action the manager itself took (F-17)");
				else accepted.push(e);
				break;
			default:
				accepted.push(e);
		}
	}
	return { accepted, errors };
}

// ---------------------------------------------------------------------------------------------------------
// Self-contained functions injected into every rule context (and used natively by testing.ts)
// ---------------------------------------------------------------------------------------------------------

/** A handler's return value as plain data: the effects it returned and the parts that were discarded. */
export interface NormalizedResult {
	readonly effects: Effect[];
	readonly errors: RuleFault[];
}

/**
 * Normalises a handler's return value (F-1: nothing, one effect or a list) to plain effect objects, copying
 * only the known fields and truncating rule-authored texts to `maxText`. A value that is not an effect is
 * discarded with code `effect_not_accepted`; a thenable (R-1: handlers are synchronous) with code `threw`, after
 * a rejection handler is attached so a native promise cannot become an unhandled rejection. SELF-CONTAINED (injected).
 */
export function normalizeResult(result: unknown, maxText: number): NormalizedResult {
	const effects: Effect[] = [];
	const errors: RuleFault[] = [];
	if (result === undefined || result === null) return { effects, errors };
	if ((typeof result === "object" || typeof result === "function") && typeof (result as { then?: unknown }).then === "function") {
		try {
			(result as { then(a: unknown, b: unknown): unknown }).then(undefined, () => undefined);
		} catch {
			// a hostile thenable: nothing to clean up
		}
		errors.push({ code: "threw", message: "the handler returned a promise or thenable; handlers must be synchronous (R-1)" });
		return { effects, errors };
	}
	const text = (x: unknown) => String(x).slice(0, maxText);
	const names = (x: unknown): string[] | null => {
		if (typeof x === "string") return [x];
		if (!Array.isArray(x)) return null;
		return Array.from(x, (n) => String(n));
	};
	const items = Array.isArray(result) ? result : [result];
	for (const item of items) {
		if (item === undefined || item === null) continue;
		const kind = typeof item === "object" ? (item as { effect?: unknown }).effect : undefined;
		const e = item as { readonly [k: string]: unknown };
		if (kind === "allow") effects.push({ effect: "allow" });
		else if (kind === "refuse") effects.push({ effect: "refuse", reason: text(e.reason ?? "") });
		else if (kind === "defer")
			effects.push({ effect: "defer", approver: String(e.approver), question: e.question === undefined || e.question === null ? null : text(e.question) });
		else if (kind === "notify") {
			const agents = names(e.agents);
			if (agents === null) errors.push({ code: "effect_not_accepted", message: "a notify effect needs a list of agent names" });
			else effects.push({ effect: "notify", agents, text: text(e.text ?? "") });
		} else if (kind === "route") {
			const deliver = names(e.deliver);
			const queue = names(e.queue);
			if (deliver === null || queue === null) errors.push({ code: "effect_not_accepted", message: "a route effect needs deliver and queue lists" });
			else effects.push({ effect: "route", deliver, queue });
		} else {
			let what: string;
			try {
				what = typeof kind === "string" ? `unknown effect ${JSON.stringify(kind.slice(0, 40))}` : `a ${typeof item} that is not an effect`;
			} catch {
				what = "a value that is not an effect";
			}
			errors.push({ code: "effect_not_accepted", message: `the handler returned ${what}` });
		}
	}
	return { effects, errors };
}

/** A thrown value as text, without trusting it. SELF-CONTAINED (injected). */
export function thrownText(error: unknown, maxText: number): string {
	try {
		if (typeof error === "object" && error !== null) {
			const e = error as { name?: unknown; message?: unknown };
			const name = typeof e.name === "string" ? e.name : "Error";
			return `${name}: ${String(e.message)}`.slice(0, maxText);
		}
		return `thrown: ${String(error)}`.slice(0, maxText);
	} catch {
		return "a value that cannot be printed was thrown";
	}
}

/** The prelude's entry points, installed on the context's global object. SELF-CONTAINED (injected). */
function installEntrypoints(
	g: { [name: string]: unknown },
	lib: {
		readonly deepFreeze: <T>(x: T) => T;
		readonly effects: unknown;
		readonly stateView: (data: unknown) => unknown;
		readonly normalize: (result: unknown) => unknown;
		readonly thrownText: (error: unknown) => string;
	},
): void {
	const { parse, stringify } = JSON;
	const defineProperty = Object.defineProperty;
	const lock = (name: string, value: unknown) => defineProperty(g, name, { value, writable: false, enumerable: false, configurable: false });
	let handlers: { [hook: string]: (...args: unknown[]) => unknown } = Object.create(null);
	let describe: ((value: unknown) => unknown) | null = null;
	// The one slot the host writes (a JSON string) before running a call script.
	defineProperty(g, "__in", { value: "", writable: true, enumerable: false, configurable: false });
	lock("__declare", (factory: unknown) => {
		try {
			if (typeof factory !== "function") return "Ethe default export is not a function (a RuleFactory, R-9)";
			const r = factory(lib.effects);
			if (r === null || typeof r !== "object") return "Ethe factory did not return a rule declaration object";
			const on = r.on;
			const onIsObject = on !== null && typeof on === "object" && !Array.isArray(on);
			const hooks: string[] = [];
			const bad: string[] = [];
			const captured = Object.create(null);
			if (onIsObject)
				for (const k of Object.keys(on)) {
					const h = on[k];
					if (typeof h === "function") {
						hooks.push(k);
						captured[k] = h;
					} else bad.push(k);
				}
			handlers = captured;
			const d = r.describe;
			describe = typeof d === "function" ? d : null;
			const copy = (x: unknown) => (x === undefined ? undefined : parse(stringify(x) ?? "null"));
			return (
				"R" +
				stringify({
					key: copy(r.key),
					scope: copy(r.scope),
					enforcement: copy(r.enforcement),
					value: copy(r.value),
					default: r.default === undefined ? undefined : copy(r.default),
					describe: typeof d === "function" ? null : copy(d),
					describe_is_function: typeof d === "function",
					on_is_object: onIsObject,
					hooks,
					bad_handlers: bad,
				})
			);
		} catch (e) {
			return "E" + lib.thrownText(e);
		}
	});
	lock("__call", () => {
		try {
			const input = parse(g.__in as string);
			const handler = handlers[input.hook];
			if (handler === undefined) return "R" + stringify({ effects: [], errors: [] });
			const result = handler(lib.deepFreeze(input.event), lib.stateView(input.state), lib.deepFreeze(input.value));
			return "R" + stringify(lib.normalize(result));
		} catch (e) {
			return "E" + lib.thrownText(e);
		}
	});
	lock("__describe", () => {
		try {
			if (describe === null) return "Ethe rule's describe is not a function";
			const s = describe(lib.deepFreeze(parse(g.__in as string)));
			return "R" + stringify(typeof s === "string" ? s : null);
		} catch (e) {
			return "E" + lib.thrownText(e);
		}
	});
}

// ---------------------------------------------------------------------------------------------------------
// Contexts
// ---------------------------------------------------------------------------------------------------------

/**
 * The globals a rule sees (R-10, R-16b): deterministic ECMAScript built-ins. Removed from a fresh context:
 * eval, Function, Date (and Math.random), console, Intl (reads the clock, ICU-dependent), WebAssembly,
 * WeakRef and FinalizationRegistry (GC timing), Atomics, SharedArrayBuffer, ArrayBuffer, DataView and the
 * typed arrays (blocking or large off-heap allocations, brief risk 8), Promise and AsyncDisposableStack (no
 * promise jobs, see the header), and anything a Node flag injects. Node 24 adds `SuppressedError` and `DisposableStack`, which are kept.
 */
export const ALLOWED_GLOBALS: readonly string[] = [
	"Object", "Array", "Number", "Boolean", "String", "Symbol", "BigInt", "RegExp", "JSON", "Math", "Reflect",
	"Proxy", "Map", "Set", "WeakMap", "WeakSet", "Iterator", "Error", "AggregateError", "EvalError", "RangeError",
	"ReferenceError", "SyntaxError", "TypeError", "URIError", "SuppressedError", "DisposableStack", "globalThis",
	"undefined", "NaN", "Infinity", "isFinite", "isNaN", "parseFloat", "parseInt", "decodeURI", "decodeURIComponent",
	"encodeURI", "encodeURIComponent", "escape", "unescape",
];

const ENTRY_POINTS = ["__in", "__declare", "__call", "__describe"];

const PRELUDE = `"use strict";
(() => {
	const deepFreeze = (${deepFreeze});
	const globMatches = (${globMatches});
	const stateViewFromData = (${stateViewFromData});
	const makeEffectConstructors = (${makeEffectConstructors});
	const normalizeResult = (${normalizeResult});
	const thrownText = (${thrownText});
	const parseTime = Date.parse;
	(${installEntrypoints})(globalThis, {
		deepFreeze,
		effects: ((e) => { for (const k of Object.keys(e)) Object.freeze(e[k]); return e; })(makeEffectConstructors()),
		stateView: (data) => stateViewFromData(data, parseTime),
		normalize: (result) => normalizeResult(result, ${RULE_TEXT_MAX_CHARS}),
		thrownText: (error) => thrownText(error, ${RULE_TEXT_MAX_CHARS}),
	});
})();`;

const LOCKDOWN = `"use strict";
(() => {
	const allow = new Set(${JSON.stringify([...ALLOWED_GLOBALS, ...ENTRY_POINTS])});
	const g = globalThis;
	Error.stackTraceLimit = 0; // a rule sees no stack frames (no host file paths), and cannot change it (Error is frozen below)
	for (const n of Reflect.ownKeys(g)) if (typeof n !== "string" || !allow.has(n)) { try { delete g[n]; } catch {} }
	const left = Reflect.ownKeys(g).filter((n) => typeof n !== "string" || !allow.has(n));
	if (left.length > 0) throw new Error("globals that cannot be removed: " + left.map(String).join(", "));
	delete Math.random;
	delete Array.fromAsync;
	const seen = new Set();
	const walk = (o) => {
		if (o === null || (typeof o !== "object" && typeof o !== "function") || seen.has(o)) return;
		seen.add(o);
		Object.freeze(o);
		for (const k of Reflect.ownKeys(o)) {
			const d = Reflect.getOwnPropertyDescriptor(o, k);
			if ("value" in d) walk(d.value); else { walk(d.get); walk(d.set); }
		}
		walk(Object.getPrototypeOf(o));
	};
	for (const n of Reflect.ownKeys(g)) if (n !== "globalThis" && n !== "__in") walk(g[n]);
	walk(Object.getPrototypeOf(g));
	// Intrinsics that no global names but syntax or a built-in method reaches: the function kinds, the
	// iterators (array, string, map, set, regexp string, generator, iterator helper, Iterator.from's wrapper).
	walk(Object.getPrototypeOf(() => {}));
	walk(Object.getPrototypeOf(function* () {}));
	walk(Object.getPrototypeOf(async () => {}));
	walk(Object.getPrototypeOf(async function* () {}));
	const iterators = [[].values(), ""[Symbol.iterator](), new Map().entries(), new Set().values(), "".matchAll(/x/g), (function* () {})()];
	if (typeof Iterator === "function" && typeof Iterator.from === "function") iterators.push(Iterator.from({ next() { return { done: true, value: undefined }; } }));
	if (typeof [].values().map === "function") iterators.push([].values().map((x) => x));
	for (const it of iterators) walk(Object.getPrototypeOf(it));
	for (const n of Reflect.ownKeys(g)) {
		if (n === "__in") continue;
		const d = Reflect.getOwnPropertyDescriptor(g, n);
		if (d.configurable || d.writable) Object.defineProperty(g, n, { writable: false, configurable: false });
	}
	Object.preventExtensions(g);
})();`;

const promisePrototype = new Script("Object.getPrototypeOf((async () => {})())", { filename: "decorum-sandbox-realm.js" });
const prelude = new Script(PRELUDE, { filename: "decorum-sandbox-prelude.js" });
const lockdown = new Script(LOCKDOWN, { filename: "decorum-sandbox-lockdown.js" });
const callScript = new Script("__call()", { filename: "decorum-sandbox-call.js" });
const describeScript = new Script("__describe()", { filename: "decorum-sandbox-describe.js" });

function newContext(owner: RealmOwner): Context {
	const ctx = createContext(vmConstants.DONT_CONTEXTIFY, {
		name: "decorum-rule",
		codeGeneration: { strings: false, wasm: false },
		microtaskMode: "afterEvaluate",
	});
	trackRealm(promisePrototype.runInContext(ctx) as object, owner);
	prelude.runInContext(ctx);
	lockdown.runInContext(ctx);
	return ctx;
}

// ---------------------------------------------------------------------------------------------------------
// The unhandled-rejection guard
// ---------------------------------------------------------------------------------------------------------

/** A rule error found after the call returned: a promise from the rule's realm was rejected and not handled. */
export interface AsyncRuleError {
	readonly file: string | null;
	readonly key: string | null;
	/** The hook the rule ran last, or null when the rejection came from loading it. */
	readonly hook: HookName | null;
	readonly code: "threw";
	readonly message: string;
}

/** Whose realm a context is: the rule (file, key) and the hook it ran last. */
export interface RealmOwner {
	file: string | null;
	key: string | null;
	lastHook: HookName | null;
}

const realms = new WeakMap<object, RealmOwner>(); // a context's Promise.prototype -> its rule
const asyncErrors: AsyncRuleError[] = [];
let guardInstalled = false;

function ownerOf(promise: unknown): RealmOwner | null {
	let p: unknown = promise;
	for (let i = 0; i < 64 && typeof p === "object" && p !== null && !types.isProxy(p); i++) {
		p = Object.getPrototypeOf(p);
		if (typeof p === "object" && p !== null && realms.has(p)) return realms.get(p)!;
	}
	return null;
}

function rejectionGuard(reason: unknown, promise: unknown): void {
	const owner = ownerOf(promise);
	if (owner !== null) {
		asyncErrors.push({
			file: owner.file,
			key: owner.key,
			hook: owner.lastHook,
			code: "threw",
			message: "a promise the rule created was rejected and not handled (handlers must be synchronous, R-1)",
		});
		return;
	}
	if (process.listenerCount("unhandledRejection") > 1) return; // another listener decides
	throw reason; // Node's default: the process ends with the rejection
}

function installRejectionGuard(): void {
	if (guardInstalled) return;
	guardInstalled = true;
	process.on("unhandledRejection", rejectionGuard);
}

/**
 * Registers a context's intrinsic Promise.prototype as a rule's realm and installs the rejection guard. The
 * sandbox calls it for every context it creates; it is exported so the guard can be tested with a context
 * whose code can create promises (rule code cannot).
 */
export function trackRealm(promisePrototype: object, owner: RealmOwner): void {
	realms.set(promisePrototype, owner);
	installRejectionGuard();
}

/** Returns and clears the asynchronous rule errors recorded since the last call (code `threw`). */
export function takeAsyncRuleErrors(): AsyncRuleError[] {
	return asyncErrors.splice(0, asyncErrors.length);
}

// ---------------------------------------------------------------------------------------------------------
// Loading
// ---------------------------------------------------------------------------------------------------------

/** What one handler call produced, before acceptEffects: normalised effects and errors. */
export interface RawCallResult {
	readonly effects: readonly Effect[];
	readonly errors: readonly RuleFault[];
	/** Wall time of the call, serialisation inside the context included. */
	readonly ms: number;
}

/** A rule loaded into its own sandbox context. */
export interface SandboxRule {
	/** The rule file, or null when loaded from text without one. */
	readonly file: string | null;
	/** The validated declaration (plain data). */
	readonly info: RuleInfo;
	/**
	 * Calls the rule's handler for `hook` inside the context under HANDLER_TIMEOUT_MS. `eventJson`,
	 * `stateJson` (a JSON StateData, state.ts) and `valueJson` are JSON texts; the kernel serialises the state
	 * once per raise and passes the same text to every rule. A rule without a handler for `hook` returns no
	 * effects. Never throws for anything the rule does: a throw is code `threw`, an overrun `timeout`.
	 */
	call(hook: HookName, eventJson: string, stateJson: string, valueJson: string): RawCallResult;
	/** The `describe` sentence for a value (R-13). Throws RuleConfigError when it cannot be produced. */
	describe(value: RuleValue): string;
}

/** Classifies what a timed script threw, without touching any object the rule may have built. */
function classify(error: unknown, limitMs: number): RuleFault {
	if (!types.isNativeError(error) || types.isProxy(error)) return { code: "threw", message: "the rule threw a value while reporting an error" };
	const code = Object.getOwnPropertyDescriptor(error, "code");
	if (code !== undefined && "value" in code && code.value === "ERR_SCRIPT_EXECUTION_TIMEOUT")
		return { code: "timeout", message: `ran longer than ${limitMs} ms` };
	const message = Object.getOwnPropertyDescriptor(error, "message");
	const text = message !== undefined && "value" in message && typeof message.value === "string" ? message.value : "error";
	return { code: "threw", message: truncateText(text) };
}

/**
 * stripTypeScriptTypes without its one ExperimentalWarning (brief risk 5; spike Q1). Node emits an
 * experimental warning once per process (it remembers the feature), synchronously inside the first call. So the
 * first call, made here when the module loads, runs with `process.emitWarning` wrapped to drop that one warning,
 * and the wrapper is removed before the call returns; every later call emits nothing. The alternatives do not
 * work or reach further: a `process.on("warning")` listener cannot stop Node's default printing, and
 * `--disable-warning=ExperimentalWarning` would have to be on every command line that loads a rule (the kernel,
 * `node --test`, the CLI) and would hide other experimental warnings too.
 */
function stripTypesQuietly(): void {
	const emitWarning = process.emitWarning;
	process.emitWarning = function (this: unknown, warning: string | Error, ...rest: unknown[]) {
		const text = typeof warning === "string" ? warning : warning.message;
		if (text.includes("stripTypeScriptTypes")) return;
		return (emitWarning as (...a: unknown[]) => void).call(process, warning, ...rest);
	} as typeof process.emitWarning;
	try {
		stripTypeScriptTypes("", { mode: "strip" });
	} finally {
		process.emitWarning = emitWarning;
	}
}
stripTypesQuietly();

function stripTypes(text: string): string {
	return stripTypeScriptTypes(text, { mode: "strip" });
}

// ---------------------------------------------------------------------------------------------------------
// The static checks (R-10, R-16f): a JavaScript tokenizer whose reading V8 confirms
// ---------------------------------------------------------------------------------------------------------
//
// The checks look at the identifiers of the stripped JavaScript, so they must know exactly which characters
// are code and which are comments, strings, template text or regular expressions. The one hard part of
// tokenizing JavaScript is the `/`: it starts a regular expression where an operand is expected and is a
// division after an operand, which depends on the grammar (`a++ / b` is a division, `if (x) /re/` a regular
// expression). `tokenize` decides it from the previous significant token and a stack of open brackets (a `)`
// remembers whether it closes an `if`/`while`/`for`/`with` head, a `}` whether it closed a block, a function
// body or an object literal, `++`/`--` whether they are postfix). That is right for ordinary code; for code
// where it might not be, `confirmTokens` makes V8 the judge: it compiles (never runs) a copy of the code in
// which each `/` the tokenizer read as a division is followed by a line break and each regular expression is
// replaced by `/#/`. Where V8 reads the same tokens the copy compiles; where V8 sees a regular expression the
// tokenizer took for a division, the line break ends that regular expression unterminated, and where V8 sees a
// division the tokenizer took for a regular expression, `#/` is not valid code: either way the copy is a syntax
// error and the rule is refused. Up to the first such disagreement both read the same tokens, so V8 is in the
// same parser state in the copy as in the original. The tokenizer also refuses outright what it does not need
// to understand: a backslash in code (unicode escapes in identifiers, e.g. `async`), any other non-ASCII
// character in code, and HTML-like comments (`<!--`, `-->`).

/** A token of the stripped JavaScript of a rule file. Comments and white space are not tokens. */
export interface Token {
	readonly kind: "name" | "punct" | "number" | "string" | "template" | "regex";
	/** The source text (a template token is one chunk: from "`" or "}" up to "${" or "`"). */
	readonly text: string;
	readonly start: number;
	readonly end: number;
	/** 1-based line. */
	readonly line: number;
	/** A line terminator (possibly inside a comment) separates it from the previous token. */
	readonly newlineBefore: boolean;
	/** A name right after `.` or `?.`: a property name, not a reference. */
	readonly property: boolean;
	/** An operand may follow this token, so a `/` after it starts a regular expression. */
	readonly operandNext: boolean;
}

/** A character sequence the tokenizer refuses (fail closed); `line` is 1-based. */
export class RuleLexError extends Error {
	readonly line: number;
	constructor(message: string, line: number) {
		super(message);
		this.name = "RuleLexError";
		this.line = line;
	}
}

const LINE_TERMINATOR = /[\n\r\u2028\u2029]/;
const WHITE_SPACE = /[\t\v\f \u00a0\ufeff\p{Zs}]/u;
const NAME_START = /[A-Za-z_$]/;
const NAME_PART = /[A-Za-z0-9_$]/;
const DIGIT = /[0-9]/;
const PUNCTUATORS = [">>>=", "...", "===", "!==", "**=", "<<=", ">>=", ">>>", "&&=", "||=", "??=", "=>", "==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--", "+=", "-=", "*=", "%=", "&=", "|=", "^=", "<<", ">>", "**", "{", "}", "(", ")", "[", "]", ";", ",", "<", ">", "+", "-", "*", "%", "&", "|", "^", "!", "~", "?", ":", "=", ".", "@", "#"];
/** Names after which an operand is expected (a `/` starts a regular expression). */
const OPERAND_AFTER_NAME = new Set(["return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do", "else", "yield", "await", "extends"]);
/** Names whose `( ... )` head is followed by a statement: a `/` after the `)` starts a regular expression. */
const CONTROL_HEADS = new Set(["if", "while", "for", "with", "catch", "switch"]);

type Group =
	| { readonly type: "paren"; readonly control: boolean; readonly fn: "statement" | "expression" | null }
	| { readonly type: "bracket" }
	| { readonly type: "brace"; readonly statements: boolean; readonly operandAfter: boolean }
	| { readonly type: "substitution" };

/**
 * Splits the stripped JavaScript of a rule file into tokens (comments and white space dropped). Throws
 * RuleLexError for what it refuses: an unterminated string, template, comment or regular expression, a
 * backslash or non-ASCII character in code, an HTML-like comment, or unbalanced brackets.
 */
export function tokenize(js: string): Token[] {
	const tokens: Token[] = [];
	const groups: Group[] = [];
	let i = 0;
	let line = 1;
	let newline = false;
	let pendingFunction: { readonly statement: boolean; readonly depth: number } | null = null;
	let pendingClass: { readonly statement: boolean; readonly depth: number } | null = null;
	let lastParen: (Group & { readonly type: "paren" }) | null = null; // the group the last `)` closed
	const fail = (message: string): never => {
		throw new RuleLexError(message, line);
	};
	const prev = (): Token | null => tokens[tokens.length - 1] ?? null;
	const top = (): Group | null => groups[groups.length - 1] ?? null;
	/** Whether the next token starts a statement (the innermost group holds statements). */
	const statementNext = (): boolean => {
		const g = top();
		if (g !== null && !(g.type === "brace" && g.statements)) return false;
		const p = prev();
		if (p === null) return true;
		if (p.kind === "name") return !p.property && (p.text === "else" || p.text === "do");
		if (p.kind !== "punct") return false;
		return p.text === ";" || p.text === "{" || ((p.text === "}" || p.text === ")") && p.operandNext);
	};
	const push = (kind: Token["kind"], start: number, startLine: number, operandNext: boolean, property = false) => {
		tokens.push({ kind, text: js.slice(start, i), start, end: i, line: startLine, newlineBefore: newline, property, operandNext });
		newline = false;
	};
	/** Counts the line terminators of js[from, to) (CRLF as one) and notes a line break. */
	const lines = (from: number, to: number) => {
		for (let k = from; k < to; k++) {
			const c = js[k] as string;
			if (c === "\n" || c === "\u2028" || c === "\u2029" || (c === "\r" && js[k + 1] !== "\n")) {
				line++;
				newline = true;
			}
		}
	};
	/** Scans template text from i (just after "`" or the "}" closing a substitution) and pushes the chunk. */
	const templateChunk = (start: number, startLine: number) => {
		for (;;) {
			if (i >= js.length) fail("an unterminated template literal");
			const c = js[i] as string;
			if (c === "\\") i += 2;
			else if (c === "`") {
				i++;
				const nl: boolean = newline;
				lines(start, i);
				newline = nl;
				push("template", start, startLine, false);
				return;
			} else if (c === "$" && js[i + 1] === "{") {
				i += 2;
				const nl: boolean = newline;
				lines(start, i);
				newline = nl;
				push("template", start, startLine, true);
				groups.push({ type: "substitution" });
				return;
			} else i++;
		}
	};
	while (i < js.length) {
		const c = js[i] as string;
		const start = i;
		const startLine = line;
		if (LINE_TERMINATOR.test(c)) {
			lines(i, i + 1);
			i++;
		} else if (WHITE_SPACE.test(c)) {
			i++;
		} else if (c === "/" && js[i + 1] === "/") {
			while (i < js.length && !LINE_TERMINATOR.test(js[i] as string)) i++;
		} else if (c === "/" && js[i + 1] === "*") {
			const end = js.indexOf("*/", i + 2);
			if (end < 0) fail("an unterminated comment");
			i = end + 2;
			lines(start, i);
		} else if (c === "/") {
			const p = prev();
			if (p === null || p.operandNext) {
				// A regular expression literal, scanned as V8 does: `\` escapes, `/` inside [...] does not end it.
				i++;
				let inClass = false;
				for (;;) {
					const d = js[i];
					if (d === undefined || LINE_TERMINATOR.test(d)) fail("an unterminated regular expression");
					if (d === "\\") {
						i++;
						if (js[i] === undefined || LINE_TERMINATOR.test(js[i] as string)) fail("an unterminated regular expression");
					} else if (d === "[") inClass = true;
					else if (d === "]") inClass = false;
					else if (d === "/" && !inClass) {
						i++;
						break;
					}
					i++;
				}
				while (i < js.length && NAME_PART.test(js[i] as string)) i++;
				push("regex", start, startLine, false);
			} else {
				i += js[i + 1] === "=" ? 2 : 1;
				push("punct", start, startLine, true);
			}
		} else if (c === "'" || c === '"') {
			i++;
			for (;;) {
				const d = js[i];
				if (d === undefined || d === "\n" || d === "\r") fail("an unterminated string literal");
				if (d === c) {
					i++;
					break;
				}
				if (d === "\\") i += js[i + 1] === "\r" && js[i + 2] === "\n" ? 3 : 2;
				else i++;
			}
			const nl: boolean = newline;
			lines(start, i); // line continuations
			newline = nl;
			push("string", start, startLine, false);
		} else if (c === "`") {
			i++;
			templateChunk(start, startLine);
		} else if (NAME_START.test(c)) {
			while (i < js.length && NAME_PART.test(js[i] as string)) i++;
			if (js[i] === "\\") fail("a backslash in code (an escape in an identifier) is not allowed in a rule file");
			const p = prev();
			const property = p !== null && p.kind === "punct" && (p.text === "." || p.text === "?.");
			const name = js.slice(start, i);
			if (!property && name === "function") pendingFunction = { statement: statementNext(), depth: groups.length };
			if (!property && name === "class") pendingClass = { statement: statementNext(), depth: groups.length };
			push("name", start, startLine, !property && OPERAND_AFTER_NAME.has(name), property);
		} else if (DIGIT.test(c) || (c === "." && DIGIT.test(js[i + 1] ?? ""))) {
			if (c === "0" && /[xXoObB]/.test(js[i + 1] ?? "")) {
				i += 2;
				while (i < js.length && /[0-9a-fA-F_]/.test(js[i] as string)) i++;
			} else {
				while (i < js.length && /[0-9_]/.test(js[i] as string)) i++;
				if (js[i] === ".") {
					i++;
					while (i < js.length && /[0-9_]/.test(js[i] as string)) i++;
				}
				if (js[i] === "e" || js[i] === "E") {
					i++;
					if (js[i] === "+" || js[i] === "-") i++;
					while (i < js.length && /[0-9_]/.test(js[i] as string)) i++;
				}
			}
			if (js[i] === "n") i++;
			push("number", start, startLine, false);
		} else if (c === "\\") {
			fail("a backslash in code (an escape in an identifier) is not allowed in a rule file");
		} else if (c.charCodeAt(0) > 0x7f) {
			fail(`the non-ASCII character U+${c.codePointAt(0)!.toString(16).toUpperCase().padStart(4, "0")} is allowed only in comments, strings and regular expressions`);
		} else {
			if (js.startsWith("<!--", i) || js.startsWith("-->", i)) fail("HTML-like comments (`<!--`, `-->`) are not allowed in a rule file");
			let p = PUNCTUATORS.find((x) => js.startsWith(x, i));
			if (p === "?." && DIGIT.test(js[i + 2] ?? "")) p = "?"; // `a?.5:b` is a conditional
			if (p === undefined) fail(`an unexpected character ${JSON.stringify(c)}`);
			const before = prev();
			i += p!.length;
			switch (p) {
				case "(": {
					const fn = pendingFunction !== null && pendingFunction.depth === groups.length ? pendingFunction : null;
					if (fn !== null) pendingFunction = null;
					const control = fn === null && before !== null && before.kind === "name" && !before.property && CONTROL_HEADS.has(before.text);
					groups.push({ type: "paren", control, fn: fn === null ? null : fn.statement ? "statement" : "expression" });
					push("punct", start, startLine, true);
					break;
				}
				case ")": {
					const g = groups.pop();
					if (g === undefined || g.type !== "paren") fail("unbalanced brackets");
					const paren = g as Group & { readonly type: "paren" };
					lastParen = paren;
					push("punct", start, startLine, paren.control);
					break;
				}
				case "[":
					groups.push({ type: "bracket" });
					push("punct", start, startLine, true);
					break;
				case "]": {
					const g = groups.pop();
					if (g === undefined || g.type !== "bracket") fail("unbalanced brackets");
					push("punct", start, startLine, false);
					break;
				}
				case "{": {
					let g: Group;
					const cls = pendingClass !== null && pendingClass.depth === groups.length ? pendingClass : null;
					if (cls !== null) {
						pendingClass = null;
						g = { type: "brace", statements: false, operandAfter: cls.statement };
					} else if (before !== null && before.kind === "punct" && before.text === ")" && lastParen !== null) {
						// a statement body, a function body or a method body
						if (lastParen.control) g = { type: "brace", statements: true, operandAfter: true };
						else g = { type: "brace", statements: true, operandAfter: lastParen.fn === "statement" };
					} else if (before !== null && before.kind === "punct" && before.text === "=>") {
						g = { type: "brace", statements: true, operandAfter: true };
					} else if (statementNext() || (before !== null && before.kind === "name" && !before.property && (before.text === "try" || before.text === "finally"))) {
						g = { type: "brace", statements: true, operandAfter: true }; // a block
					} else g = { type: "brace", statements: false, operandAfter: false }; // an object literal
					groups.push(g);
					push("punct", start, startLine, true);
					break;
				}
				case "}": {
					const g = groups.pop();
					if (g === undefined || (g.type !== "brace" && g.type !== "substitution")) fail("unbalanced brackets");
					if (g!.type === "substitution") {
						templateChunk(start, startLine);
						break;
					}
					push("punct", start, startLine, (g as { operandAfter: boolean }).operandAfter);
					break;
				}
				case "++":
				case "--": {
					const postfix = before !== null && !before.operandNext && !newline;
					push("punct", start, startLine, !postfix);
					break;
				}
				default:
					push("punct", start, startLine, true);
			}
		}
	}
	if (groups.length > 0) fail("unbalanced brackets");
	return tokens;
}

/**
 * The identifiers R-10 lists: the sandbox removes them from a rule's scope, and the loader refuses them so the
 * author gets an early, clear error (`Math.random` is checked as `Math.random`; dynamic `import()` with
 * every other `import`). As a property name (`x.Date`) or an object key (`{ Date: 1 }`) they are allowed.
 */
export const FORBIDDEN_IDENTIFIERS: readonly string[] = [
	"process", "require", "fetch", "setTimeout", "setInterval", "setImmediate", "clearTimeout", "clearInterval",
	"clearImmediate", "queueMicrotask", "eval", "Function", "Date",
];

const isName = (t: Token | undefined, text?: string): t is Token => t !== undefined && t.kind === "name" && !t.property && (text === undefined || t.text === text);
const isPunct = (t: Token | undefined, ...texts: string[]): boolean => t !== undefined && t.kind === "punct" && texts.includes(t.text);

/**
 * Has V8 confirm the tokenizer's reading of `js[0, end)` (see the section comment). `wrap` turns a body into
 * the script to compile. Returns null when V8 agrees, else the token where they first disagree.
 */
function firstDisagreement(js: string, tokens: readonly Token[], end: number, wrap: (body: string) => string): Token | null {
	const slashes = tokens.filter((t) => t.end <= end && (t.kind === "regex" || (t.kind === "punct" && (t.text === "/" || t.text === "/="))));
	const compiles = (n: number): boolean => {
		const armed = new Set(slashes.slice(0, n));
		let body = "";
		let at = 0;
		for (const t of tokens) {
			if (t.end > end) break;
			if (!armed.has(t)) continue;
			body += js.slice(at, t.start) + (t.kind === "regex" ? "/#/" : `${t.text}\n`);
			at = t.end;
		}
		body += js.slice(at, end);
		try {
			new Script(wrap(body));
			return true;
		} catch {
			return false;
		}
	};
	if (compiles(slashes.length)) return null;
	// The first disagreement is the smallest n for which arming the first n slashes fails to compile.
	let lo = 0;
	let hi = slashes.length;
	while (lo + 1 < hi) {
		const mid = (lo + hi) >> 1;
		if (compiles(mid)) lo = mid;
		else hi = mid;
	}
	return slashes[hi - 1] ?? null;
}

/**
 * The static checks of R-10, R-11 and R-16f and the rewrite of R-16b. Returns the script text that evaluates
 * to `__declare(<the factory>)`. Throws RuleConfigError naming the file.
 */
export function toDeclareScript(text: string, where: string, file: string | null): string {
	const fail = (problem: string): never => {
		throw new RuleConfigError(`${where}: ${problem}`, file, null);
	};
	let js = "";
	try {
		js = stripTypes(text);
	} catch (e) {
		const code = types.isNativeError(e) ? (e as { code?: unknown }).code : undefined;
		const message = types.isNativeError(e) ? e.message.split("\n")[0] : String(e);
		if (code === "ERR_INVALID_TYPESCRIPT_SYNTAX") {
			// The stripper reports no position; V8 does when the text is also invalid JavaScript.
			let at = "";
			try {
				new Script(text, { filename: where });
			} catch (js) {
				const first = types.isNativeError(js) ? (js.stack ?? "").split("\n")[0] : "";
				if (first) at = ` (${first})`;
			}
			fail(`syntax error: ${message}${at}`);
		}
		fail(`TypeScript that cannot be stripped (R-11)${typeof code === "string" ? ` [${code}]` : ""}: ${message}`);
	}
	let tokens: Token[] = [];
	try {
		tokens = tokenize(js);
	} catch (e) {
		if (e instanceof RuleLexError) fail(`line ${e.line}: ${e.message} (R-16f)`);
		throw e;
	}
	// `import` in any form: a value import, a dynamic import() (a promise, even when it is refused), import.meta.
	for (const [k, t] of tokens.entries()) {
		if (!isName(t, "import")) continue;
		const next = tokens[k + 1];
		if (isPunct(next, "(")) fail(`line ${t.line}: dynamic import() is not allowed in a rule file (R-10, R-16f)`);
		if (isPunct(next, ".")) fail(`line ${t.line}: import.meta is not allowed in a rule file (R-10)`);
		fail(`line ${t.line}: only \`import type\` is allowed in a rule file; a value import was found (R-10)`);
	}
	// R-16f: no `async` and no `await` anywhere in code (async functions and generators, `for await`), even as a
	// property name, so rule code can create no promise.
	const keyword = tokens.find((t) => t.kind === "name" && (t.text === "async" || t.text === "await"));
	if (keyword !== undefined)
		fail(`line ${keyword.line}: \`${keyword.text}\` is not allowed in a rule file: handlers are synchronous and rule code creates no promises (R-1, R-16f)`);
	// R-10: the identifiers the sandbox removes.
	for (const [k, t] of tokens.entries()) {
		if (!isName(t)) continue;
		const objectKey = isPunct(tokens[k - 1], "{", ",") && isPunct(tokens[k + 1], ":");
		const name = FORBIDDEN_IDENTIFIERS.includes(t.text) && !objectKey ? t.text : t.text === "Math" && isPunct(tokens[k + 1], ".", "?.") && tokens[k + 2]?.text === "random" ? "Math.random" : null;
		if (name !== null) fail(`line ${t.line}: \`${name}\` is not allowed in a rule file: a rule uses only deterministic ECMAScript built-ins (R-10)`);
	}
	// R-10: one export, the last statement, `export default <name>;`.
	let n = tokens.length;
	if (isPunct(tokens[n - 1], ";")) n--;
	const exp = tokens[n - 3];
	const name = tokens[n - 1];
	const before = exp === undefined ? "" : js.slice(0, exp.start);
	if (n < 3 || !isName(exp, "export") || !isName(tokens[n - 2], "default") || !isName(name) || (before.length > 0 && !/[\s;}]$/.test(before)))
		fail("the default export must be the file's last statement, written `export default <name>;` (R-10)");
	const other = tokens.find((t) => isName(t, "export") && t !== exp);
	if (other !== undefined) fail(`line ${other.line}: a rule file has one export, the final \`export default <name>;\` (R-10)`);
	// The wrapper opens on line 1 with no newline, so error line numbers match the .ts file.
	const wrap = (body: string) => `__declare((function () { "use strict"; ${body}return ${name!.text};\n})())`;
	const source = wrap(before);
	const disagreement = firstDisagreement(js, tokens, exp!.start, wrap);
	if (disagreement !== null) {
		try {
			new Script(source);
		} catch {
			return source; // plain invalid JavaScript: the loader reports the syntax error with its position
		}
		fail(
			`line ${disagreement.line}: the loader cannot tell whether this \`/\` starts a regular expression or is a division (R-16f); put the regular expression or the division in parentheses`,
		);
	}
	return source;
}

/**
 * Loads a rule from its source text into a new context (R-16b), runs the factory, and validates the
 * declaration as the registry does (with the key = file name check when `file` is given). Throws
 * RuleConfigError naming the file.
 */
export function loadRuleSource(text: string, file: string | null): SandboxRule {
	const where = file ?? "rule";
	const source = toDeclareScript(text, where, file);
	const owner: RealmOwner = { file, key: null, lastHook: null };
	let ctx: Context;
	try {
		ctx = newContext(owner);
	} catch (e) {
		throw new RuleConfigError(`${where}: the rule sandbox cannot be set up: ${classify(e, 0).message}`, file, null);
	}
	let script: Script;
	try {
		script = new Script(source, { filename: file ?? "rule.ts" });
	} catch (e) {
		const line = types.isNativeError(e) ? (e.stack ?? "").split("\n")[0] : "";
		throw new RuleConfigError(`${where}: syntax error: ${classify(e, 0).message}${line ? ` (${line})` : ""}`, file, null);
	}
	let out: unknown;
	try {
		out = script.runInContext(ctx, { timeout: RULE_LOAD_TIMEOUT_MS });
	} catch (e) {
		const fault = classify(e, RULE_LOAD_TIMEOUT_MS);
		throw new RuleConfigError(
			fault.code === "timeout"
				? `${where}: loading the rule ran longer than ${RULE_LOAD_TIMEOUT_MS} ms (a loop at the top level or in the factory?) (R-16b)`
				: `${where}: loading the rule threw: ${fault.message}`,
			file,
			null,
		);
	}
	if (typeof out !== "string") throw new RuleConfigError(`${where}: the rule did not load`, file, null);
	if (out[0] !== "R") throw new RuleConfigError(`${where}: loading the rule threw: ${out.slice(1)}`, file, null);
	const decl = JSON.parse(out.slice(1)) as RuleDeclaration;
	const runDescribe = (value: RuleValue): unknown => {
		(ctx as { __in: string }).__in = JSON.stringify(value);
		let r: unknown;
		try {
			r = describeScript.runInContext(ctx, { timeout: HANDLER_TIMEOUT_MS });
		} catch (e) {
			throw new RuleConfigError(`${where}: describe(${JSON.stringify(value)}) failed: ${classify(e, HANDLER_TIMEOUT_MS).message}`, file, owner.key);
		}
		if (typeof r !== "string" || r[0] !== "R")
			throw new RuleConfigError(`${where}: describe(${JSON.stringify(value)}) threw: ${typeof r === "string" ? r.slice(1) : "?"}`, file, owner.key);
		return JSON.parse(r.slice(1));
	};
	const info = validateDeclaration(decl, file, runDescribe);
	owner.key = info.key;
	const hooks = new Set<string>(info.hooks);
	return {
		file,
		info,
		call(hook, eventJson, stateJson, valueJson) {
			if (!hooks.has(hook)) return { effects: [], errors: [], ms: 0 };
			owner.lastHook = hook;
			const t0 = performance.now();
			(ctx as { __in: string }).__in = `{"hook":${JSON.stringify(hook)},"event":${eventJson},"state":${stateJson},"value":${valueJson}}`;
			let r: unknown;
			try {
				r = callScript.runInContext(ctx, { timeout: HANDLER_TIMEOUT_MS });
			} catch (e) {
				return { effects: [], errors: [classify(e, HANDLER_TIMEOUT_MS)], ms: performance.now() - t0 };
			} finally {
				(ctx as { __in: string }).__in = "";
			}
			const ms = performance.now() - t0;
			if (typeof r !== "string") return { effects: [], errors: [{ code: "threw", message: "the handler call returned no result" }], ms };
			if (r[0] !== "R") return { effects: [], errors: [{ code: "threw", message: r.slice(1) }], ms };
			const parsed = JSON.parse(r.slice(1)) as Partial<NormalizedResult>;
			const effects = Array.isArray(parsed.effects) ? parsed.effects : [];
			const errors = Array.isArray(parsed.errors) ? parsed.errors : [];
			return { effects, errors, ms };
		},
		describe(value) {
			if (info.describe !== null) {
				const s = info.describe[String(value)];
				if (s === undefined) throw new RuleConfigError(`${where}: no describe sentence for ${JSON.stringify(value)}`, file, info.key);
				return s;
			}
			const s = runDescribe(value);
			if (typeof s !== "string") throw new RuleConfigError(`${where}: describe(${JSON.stringify(value)}) is not a string`, file, info.key);
			return s;
		},
	};
}

/** Reads a rule file and loads it (loadRuleSource with the key = file name check). Throws RuleConfigError. */
export function loadRuleFile(path: string | URL): SandboxRule {
	const file = typeof path === "string" ? path : fileURLToPath(path);
	let text: string;
	try {
		text = readFileSync(file, "utf8");
	} catch {
		throw new RuleConfigError(`${file}: cannot read the rule file`, file, null);
	}
	return loadRuleSource(text, file);
}
