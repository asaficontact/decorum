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
//   runs first; then every global not on ALLOWED_GLOBALS is deleted (fail closed: a global that cannot be
//   deleted, e.g. `gc` under --expose-gc, makes the load fail), `Math.random` is deleted, every intrinsic is
//   frozen (Function.prototype included) and the global object is made non-extensible with every binding
//   read-only, so rule code can neither tamper with built-ins nor keep state in globals between calls.
// - Calling (R-16c). The host writes `{hook, event, state, value}` as ONE JSON STRING into the context slot
//   `__in` and runs the precompiled `__call()` script with `timeout: HANDLER_TIMEOUT_MS`. Inside, the input
//   is parsed and deep-frozen, the handler runs, and its return value is normalised and serialised to JSON
//   inside the context, so getters, Proxies and `toJSON` run under the timeout. The host accepts only a
//   string back. No host object or function ever enters a context (a host function carries the host's
//   `Function`, which ignores the context's code-generation setting), and the host never calls a function or
//   reads a property of a value a rule built: errors are classified with `util.types` and own data
//   descriptors only.
// - No promises (beyond the spike; R-1: handlers are synchronous). Rule code cannot create a promise: the
//   loader rejects the keywords `async` and `await` (a small lexer skips comments, strings, template text and
//   regular expressions), `Promise` is not on the allow-list, `Array.fromAsync` is deleted, and `import()` is
//   rejected statically. Reason: when async hooks or promise hooks are enabled in the process (node:test
//   enables them; AsyncLocalStorage on Node 22 too), a timeout that terminates a promise job inside the
//   context leaves Node's async-hook stack corrupted and Node aborts the whole process ("async hook stack has
//   become corrupted"), which `microtaskMode: "afterEvaluate"` alone does not prevent. With no promise there is
//   no promise job, no unhandled rejection and no such abort.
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
export function errorText(error: unknown, maxText: number): string {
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
		readonly errorText: (error: unknown) => string;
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
			return "E" + lib.errorText(e);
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
			return "E" + lib.errorText(e);
		}
	});
	lock("__describe", () => {
		try {
			if (describe === null) return "Ethe rule's describe is not a function";
			const s = describe(lib.deepFreeze(parse(g.__in as string)));
			return "R" + stringify(typeof s === "string" ? s : null);
		} catch (e) {
			return "E" + lib.errorText(e);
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
	const errorText = (${errorText});
	const parseTime = Date.parse;
	(${installEntrypoints})(globalThis, {
		deepFreeze,
		effects: makeEffectConstructors(),
		stateView: (data) => stateViewFromData(data, parseTime),
		normalize: (result) => normalizeResult(result, ${RULE_TEXT_MAX_CHARS}),
		errorText: (error) => errorText(error, ${RULE_TEXT_MAX_CHARS}),
	});
})();`;

const LOCKDOWN = `"use strict";
(() => {
	const allow = new Set(${JSON.stringify([...ALLOWED_GLOBALS, ...ENTRY_POINTS])});
	const g = globalThis;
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
	walk(Object.getPrototypeOf(() => {}));
	walk(Object.getPrototypeOf(function* () {}));
	walk(Object.getPrototypeOf(async () => {}));
	walk(Object.getPrototypeOf(async function* () {}));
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

let stripping = false;
/** stripTypeScriptTypes without its one ExperimentalWarning (brief risk 5; spike Q1). */
function stripTypes(text: string): string {
	const emitWarning = process.emitWarning;
	if (!stripping) {
		stripping = true;
		process.emitWarning = function (this: unknown, warning: string | Error, ...rest: unknown[]) {
			const text = typeof warning === "string" ? warning : warning.message;
			if (text.includes("stripTypeScriptTypes")) return;
			return (emitWarning as (...a: unknown[]) => void).call(process, warning, ...rest);
		} as typeof process.emitWarning;
	}
	try {
		return stripTypeScriptTypes(text, { mode: "strip" });
	} finally {
		process.emitWarning = emitWarning;
		stripping = false;
	}
}

const IDENT_START = /[A-Za-z_$\u0080-\uffff]/;
const IDENT_PART = /[\w$\u0080-\uffff]/;
/** After one of these tokens a `/` starts a regular expression, not a division. */
const BEFORE_REGEX = new Set(["return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do", "else", "yield"]);

/**
 * The first occurrence of one of `names` as an identifier or keyword in JavaScript text (comments, string
 * literals, template text and regular-expression literals skipped), with its 1-based line, or null.
 */
export function findKeyword(js: string, names: readonly string[]): { readonly name: string; readonly line: number } | null {
	const wanted = new Set(names);
	const templates: number[] = []; // brace depth at which each open template's `${` was entered
	let depth = 0;
	let prev: string | null = null; // the previous significant token: an identifier, a number, or a punctuator
	let i = 0;
	const line = (at: number) => js.slice(0, at).split("\n").length;
	const skipString = (quote: string) => {
		i++;
		while (i < js.length && js[i] !== quote) i += js[i] === "\\" ? 2 : 1;
		i++;
	};
	const skipTemplateText = () => {
		// at the character after "`" or after the "}" closing a substitution
		while (i < js.length) {
			const c = js[i];
			if (c === "\\") i += 2;
			else if (c === "`") {
				i++;
				return;
			} else if (c === "$" && js[i + 1] === "{") {
				i += 2;
				templates.push(depth);
				depth++;
				return;
			} else i++;
		}
	};
	while (i < js.length) {
		const c = js[i] as string;
		if (c === "/" && js[i + 1] === "/") {
			while (i < js.length && js[i] !== "\n") i++;
		} else if (c === "/" && js[i + 1] === "*") {
			const end = js.indexOf("*/", i + 2);
			i = end < 0 ? js.length : end + 2;
		} else if (c === "'" || c === '"') {
			skipString(c);
			prev = "string";
		} else if (c === "`") {
			i++;
			skipTemplateText();
			prev = "string";
		} else if (c === "/" && (prev === null || BEFORE_REGEX.has(prev) || (!IDENT_PART.test(prev[prev.length - 1] as string) && prev !== ")" && prev !== "]" && prev !== "}" && prev !== "string"))) {
			i++;
			let inClass = false;
			while (i < js.length && (js[i] !== "/" || inClass) && js[i] !== "\n") {
				if (js[i] === "\\") i++;
				else if (js[i] === "[") inClass = true;
				else if (js[i] === "]") inClass = false;
				i++;
			}
			i++;
			while (i < js.length && IDENT_PART.test(js[i] as string)) i++;
			prev = "string";
		} else if (IDENT_START.test(c)) {
			const start = i;
			while (i < js.length && IDENT_PART.test(js[i] as string)) i++;
			const name = js.slice(start, i);
			if (wanted.has(name)) return { name, line: line(start) };
			prev = name;
		} else if (/[0-9]/.test(c)) {
			while (i < js.length && /[\w.]/.test(js[i] as string)) i++;
			prev = "0";
		} else if (/\s/.test(c)) {
			i++;
		} else {
			if (c === "{") depth++;
			else if (c === "}") {
				depth--;
				if (templates.length > 0 && templates[templates.length - 1] === depth) {
					templates.pop();
					i++;
					skipTemplateText();
					prev = "string";
					continue;
				}
			}
			prev = c;
			i++;
		}
	}
	return null;
}

const FINAL_EXPORT = /export\s+default\s+([A-Za-z_$][\w$]*)\s*;?\s*$/;

/**
 * The static checks of R-10 and R-11 and the rewrite of R-16b. Returns the script text that evaluates to
 * `__declare(<the factory>)`. Throws RuleConfigError naming the file.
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
	if (/^[ \t]*import(?=[\s{*"'])\s*(?![(.])/m.test(js))
		fail("only `import type` is allowed in a rule file; a value import was found (R-10)");
	if (/\bimport\s*\(/.test(js)) fail("dynamic import() is not allowed in a rule file (R-10)");
	const keyword = findKeyword(js, ["async", "await"]);
	if (keyword !== null)
		fail(`line ${keyword.line}: \`${keyword.name}\` is not allowed in a rule file: handlers are synchronous and rule code creates no promises (R-1)`);
	if (/\bimport\s*\.\s*meta\b/.test(js)) fail("import.meta is not allowed in a rule file (R-10)");
	const m = FINAL_EXPORT.exec(js);
	const before = m === null ? "" : js.slice(0, m.index);
	if (m === null || (before.length > 0 && !/[\s;}]$/.test(before)))
		fail("the default export must be the file's last statement, written `export default <name>;` (R-10)");
	if (/^[ \t]*export\b/m.test(before)) fail("a rule file has one export, the final `export default <name>;` (R-10)");
	// The wrapper opens on line 1 with no newline, so error line numbers match the .ts file.
	return `__declare((function () { "use strict"; ${before}return ${m![1]};\n})())`;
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
