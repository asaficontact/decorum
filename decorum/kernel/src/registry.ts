// The rule registry (P1 03 R-9, R-12 to R-14, R-16 to R-19; P1 02 K-8).
//
// Validates rule declarations, discovers a version folder's rule files, rejects duplicate keys, reads the
// rulebook into a RulebookView and checks every rule's rulebook value against its value spec. Every error is
// a RuleConfigError whose message starts with the offending file: the kernel exits 2 on it (K-8, Q-M1-7).
//
// This module does not import sandbox.ts (K-11: only hooks.ts does). The function that loads one rule file
// is passed in (`load`); the kernel passes the sandbox's loader, the tests may pass a fake.
//
// No bare npm import here: testing.ts imports this module, and testing.ts must type-check without
// node_modules. The YAML parser is loaded with createRequire, only when a rulebook is read.

import { readdirSync, readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join } from "node:path";
import type { Enforcement, EventBase, HookName, RoleCardTools, RuleValue, RulebookView, Scope, ScalarValueSpec, ValueSpec } from "./api.ts";
import { HOOKS } from "./api.ts";
import { DESCRIBE_MAX_CHARS } from "./constants.ts";

/** A configuration error that names the offending file (exit code 2, K-8). */
export class RuleConfigError extends Error {
	readonly file: string | null;
	readonly key: string | null;
	constructor(message: string, file: string | null = null, key: string | null = null) {
		super(message);
		this.name = "RuleConfigError";
		this.file = file;
		this.key = key;
	}
}

/**
 * A rule declaration as plain data, copied out of a factory's return value (by the sandbox, or natively by
 * the test harness) before validation. Nothing here is trusted yet.
 */
export interface RuleDeclaration {
	readonly key: unknown;
	readonly scope: unknown;
	readonly enforcement: unknown;
	readonly value: unknown;
	readonly default: unknown;
	/** The `describe` object, or null when `describe` is a function (then `describe_is_function`). */
	readonly describe: unknown;
	readonly describe_is_function: boolean;
	/** False when `on` is missing or not a plain object. */
	readonly on_is_object: boolean;
	/** Keys of `on` whose value is a function. */
	readonly hooks: readonly string[];
	/** Keys of `on` whose value is not a function. */
	readonly bad_handlers: readonly string[];
}

/** A validated declaration. */
export interface RuleInfo {
	readonly key: string;
	readonly scope: readonly Scope[];
	readonly enforcement: Enforcement;
	readonly value: ValueSpec;
	readonly default: RuleValue;
	/** The `describe` object, or null when `describe` is a function. */
	readonly describe: { readonly [value: string]: string } | null;
	/** The hooks the rule handles, in `on` order. */
	readonly hooks: readonly HookName[];
}

/** Rule keys: dot-separated segments of lower-case letters, digits and `_`, each starting with a letter. */
export const RULE_KEY_PATTERN = /^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$/;
/** Field names of a thread type that are not rule keys (section 6.1). */
const THREAD_TYPE_FIELDS = ["description", "auto_open", "auto_join"];
const SCOPES: readonly string[] = ["forum", "thread_type"];
const ENFORCEMENTS: readonly string[] = ["prevented", "detected", "prompt"];

const isObject = (x: unknown): x is { readonly [k: string]: unknown } => typeof x === "object" && x !== null && !Array.isArray(x);
const show = (x: unknown): string => {
	const s = JSON.stringify(x);
	return s === undefined ? String(x) : s.length > 80 ? `${s.slice(0, 77)}...` : s;
};

/** Why `spec` is not a valid value spec (R-12), or null. `nested` forbids the object kind. */
export function specProblem(spec: unknown, nested = false): string | null {
	if (!isObject(spec)) return "the value spec must be an object with a `kind`";
	switch (spec.kind) {
		case "enum": {
			const v = spec.values;
			if (!Array.isArray(v) || v.length === 0) return "an enum value spec needs a non-empty `values` list";
			if (!v.every((x) => typeof x === "string" && x.length > 0)) return "enum values must be non-empty strings";
			if (new Set(v).size !== v.length) return "enum values must be distinct";
			return null;
		}
		case "bool":
			return null;
		case "int": {
			const bound = (b: unknown) => b === null || (typeof b === "number" && Number.isSafeInteger(b));
			if (!bound(spec.min) || !bound(spec.max)) return "an int value spec needs integer or null `min` and `max`";
			if (typeof spec.min === "number" && typeof spec.max === "number" && spec.min > spec.max) return "`min` is above `max`";
			if (spec.nullable !== undefined && typeof spec.nullable !== "boolean") return "`nullable` must be a boolean";
			return null;
		}
		case "object": {
			if (nested) return "an object value spec cannot be nested";
			if (!isObject(spec.fields) || Object.keys(spec.fields).length === 0) return "an object value spec needs non-empty `fields`";
			for (const [name, field] of Object.entries(spec.fields)) {
				if (!/^[a-z][a-z0-9_]*$/.test(name)) return `field name ${show(name)} is not valid`;
				const p = specProblem(field, true);
				if (p !== null) return `field ${name}: ${p}`;
			}
			return null;
		}
		default:
			return `unknown value kind ${show(spec.kind)} (enum, bool, int or object)`;
	}
}

/** Why `value` is not a value of `spec`, or null (R-12, R-17). `spec` must be valid. */
export function valueProblem(spec: ValueSpec, value: unknown): string | null {
	switch (spec.kind) {
		case "enum":
			return typeof value === "string" && spec.values.includes(value) ? null : `${show(value)} is not one of ${spec.values.join(", ")}`;
		case "bool":
			return typeof value === "boolean" ? null : `${show(value)} is not true or false`;
		case "int": {
			if (value === null) return spec.nullable === true ? null : "null is not allowed";
			if (typeof value !== "number" || !Number.isSafeInteger(value)) return `${show(value)} is not an integer`;
			if (spec.min !== null && value < spec.min) return `${value} is below the minimum ${spec.min}`;
			if (spec.max !== null && value > spec.max) return `${value} is above the maximum ${spec.max}`;
			return null;
		}
		case "object": {
			if (!isObject(value)) return `${show(value)} is not an object`;
			for (const k of Object.keys(value)) if (!Object.hasOwn(spec.fields, k)) return `unknown field ${k}`;
			for (const [k, f] of Object.entries(spec.fields)) {
				if (!Object.hasOwn(value, k)) return `missing field ${k}`;
				const p = valueProblem(f as ScalarValueSpec, value[k]);
				if (p !== null) return `field ${k}: ${p}`;
			}
			return null;
		}
	}
}

function scalarValues(spec: ScalarValueSpec, dflt: RuleValue): RuleValue[] {
	switch (spec.kind) {
		case "enum":
			return [...spec.values];
		case "bool":
			return [true, false];
		case "int": {
			const out: RuleValue[] = [];
			if (spec.min !== null) out.push(spec.min);
			if (spec.max !== null) out.push(spec.max);
			if (typeof dflt === "number") out.push(dflt);
			if (spec.nullable === true) out.push(null);
			if (out.length === 0) out.push(0);
			return out;
		}
	}
}

/**
 * Every value a test should cover: each enum value; true and false; for int the bounds, the default and
 * null if nullable; for an object, the default and the default with each field set to each of its values.
 */
export function valuesOfSpec(spec: ValueSpec, dflt: RuleValue): RuleValue[] {
	let out: RuleValue[];
	if (spec.kind === "object") {
		const base = isObject(dflt) ? dflt : {};
		out = [base];
		for (const [k, f] of Object.entries(spec.fields))
			for (const v of scalarValues(f as ScalarValueSpec, (base as { [k: string]: RuleValue })[k] ?? null))
				out.push({ ...base, [k]: v as string | number | boolean | null });
	} else out = scalarValues(spec, dflt);
	const seen = new Set<string>();
	return out.filter((v) => {
		const s = JSON.stringify(v);
		if (seen.has(s)) return false;
		seen.add(s);
		return true;
	});
}

/**
 * Validates a declaration as the registry does (R-9, R-12 to R-14, R-16): key (and key = file name when a
 * file is given), scope, enforcement, value spec, default in the spec, a `describe` sentence per value
 * within DESCRIBE_MAX_CHARS, only known hook names in `on`. `describe` evaluates a function `describe` for a
 * value. Throws RuleConfigError naming the file.
 */
export function validateDeclaration(decl: RuleDeclaration, file: string | null, describe: (value: RuleValue) => unknown): RuleInfo {
	const key = typeof decl.key === "string" ? decl.key : null;
	const where = file ?? (key !== null ? `rule ${key}` : "rule");
	const fail = (problem: string): never => {
		throw new RuleConfigError(`${where}: ${problem}`, file, key);
	};
	if (key === null) fail("`key` must be a string");
	const k = key as string;
	if (!RULE_KEY_PATTERN.test(k)) fail(`key ${show(k)} is not a valid rule key (dot-separated lower-case words: ${RULE_KEY_PATTERN.source})`);
	if (THREAD_TYPE_FIELDS.includes(k)) fail(`key ${show(k)} is reserved for a thread type field`);
	if (file !== null) {
		const name = basename(file).replace(/\.ts$/, "");
		if (name !== k) fail(`key ${show(k)} does not match the file name (expected key ${show(name)}, R-9)`);
	}
	const scope = decl.scope;
	if (!Array.isArray(scope) || scope.length === 0 || !scope.every((s) => SCOPES.includes(s)) || new Set(scope).size !== scope.length)
		fail(`scope ${show(scope)} must be a non-empty list of distinct "forum" and "thread_type"`);
	if (typeof decl.enforcement !== "string" || !ENFORCEMENTS.includes(decl.enforcement))
		fail(`enforcement ${show(decl.enforcement)} must be "prevented", "detected" or "prompt" (R-13a)`);
	const sp = specProblem(decl.value);
	if (sp !== null) fail(`value: ${sp}`);
	const spec = decl.value as ValueSpec;
	if (decl.default === undefined) fail("`default` is missing");
	const dp = valueProblem(spec, decl.default);
	if (dp !== null) fail(`default ${show(decl.default)} is not in the value spec: ${dp}`);
	const dflt = decl.default as RuleValue;
	if (!decl.on_is_object) fail("`on` must be an object mapping hook names to handlers");
	for (const h of [...decl.hooks, ...decl.bad_handlers])
		if (!(HOOKS as readonly string[]).includes(h)) fail(`on: unknown hook ${show(h)} (R-14)`);
	if (decl.bad_handlers.length > 0) fail(`on: the handler for ${decl.bad_handlers.join(", ")} is not a function`);
	let sentences: { readonly [value: string]: string } | null = null;
	const checkSentence = (value: RuleValue, s: unknown) => {
		if (typeof s !== "string" || s.trim().length === 0) fail(`describe: no sentence for value ${show(value)} (R-13)`);
		if ((s as string).length > DESCRIBE_MAX_CHARS)
			fail(`describe: the sentence for value ${show(value)} has ${(s as string).length} characters, more than ${DESCRIBE_MAX_CHARS} (R-13)`);
	};
	if (decl.describe_is_function) {
		for (const v of valuesOfSpec(spec, dflt)) checkSentence(v, describe(v));
	} else {
		if (!isObject(decl.describe)) fail("`describe` must be an object with one sentence per value, or a function of the value");
		const d = decl.describe as { readonly [k: string]: unknown };
		let keys: string[];
		if (spec.kind === "enum") keys = [...spec.values];
		else if (spec.kind === "bool") keys = ["true", "false"];
		else return fail(`describe must be a function of the value for an ${spec.kind} value (R-13)`);
		for (const v of keys) checkSentence(v, Object.hasOwn(d, v) ? d[v] : undefined);
		for (const extra of Object.keys(d)) if (!keys.includes(extra)) fail(`describe: ${show(extra)} is not a value of the rule`);
		sentences = d as { readonly [k: string]: string };
	}
	return {
		key: k,
		scope: scope as Scope[],
		enforcement: decl.enforcement as Enforcement,
		value: spec,
		default: dflt,
		describe: sentences,
		hooks: decl.hooks as HookName[],
	};
}

// ---------------------------------------------------------------------------------------------------------
// Version folders
// ---------------------------------------------------------------------------------------------------------

/** A loaded rule as the registry sees it (the sandbox's SandboxRule satisfies this). */
export interface RegistryEntry {
	readonly file: string | null;
	readonly info: RuleInfo;
}

/** The rules of a version, sorted by key (F-6: plain string comparison). */
export interface Registry<R extends RegistryEntry = RegistryEntry> {
	readonly rules: readonly R[];
	readonly byKey: ReadonlyMap<string, R>;
}

/** `<versionDir>/rules/*.ts` except `*.test.ts`, sorted by file name (R-16). Throws RuleConfigError. */
export function discoverRuleFiles(versionDir: string): string[] {
	const dir = join(versionDir, "rules");
	let names: string[];
	try {
		if (!statSync(dir).isDirectory()) throw new Error("not a directory");
		names = readdirSync(dir);
	} catch {
		throw new RuleConfigError(`${dir}: the version folder has no rules/ directory`, dir, null);
	}
	return names
		.filter((n) => n.endsWith(".ts") && !n.endsWith(".test.ts"))
		.sort()
		.map((n) => join(dir, n));
}

/** Builds a registry from loaded rules: rejects a duplicate key naming both files (R-16). */
export function buildRegistry<R extends RegistryEntry>(rules: readonly R[]): Registry<R> {
	const byKey = new Map<string, R>();
	for (const r of rules) {
		const prev = byKey.get(r.info.key);
		if (prev !== undefined)
			throw new RuleConfigError(`${r.file ?? r.info.key}: duplicate rule key ${show(r.info.key)}, also declared by ${prev.file ?? "another rule"} (R-16)`, r.file, r.info.key);
		byKey.set(r.info.key, r);
	}
	const sorted = [...rules].sort((a, b) => (a.info.key < b.info.key ? -1 : a.info.key > b.info.key ? 1 : 0));
	return { rules: sorted, byKey };
}

/** Discovers and loads every rule file of a version folder with `load`, then builds the registry. */
export function loadRegistry<R extends RegistryEntry>(versionDir: string, load: (file: string) => R): Registry<R> {
	return buildRegistry(discoverRuleFiles(versionDir).map((f) => load(f)));
}

// ---------------------------------------------------------------------------------------------------------
// Rulebooks
// ---------------------------------------------------------------------------------------------------------

let yamlParse: ((text: string) => unknown) | null = null;
function parseYaml(text: string): unknown {
	if (yamlParse === null) {
		const yaml = createRequire(import.meta.url)("yaml") as { parse(text: string): unknown };
		yamlParse = (t) => yaml.parse(t);
	}
	return yamlParse(text);
}

const NEW_SECTIONS = ["name", "description", "limits", "forum", "thread_types", "norms"];
const LIMIT_KEYS = ["usd_per_trial", "wall_clock_sec"];
const isScalar = (x: unknown) => x === null || ["string", "number", "boolean"].includes(typeof x);

/**
 * A rulebook's raw YAML data as a RulebookView. Two formats: the phase 1 format (section 6.1: `forum`,
 * `thread_types`, `limits`), and until M4 the legacy format of `base_forum/rulebooks/` (K-12: top-level
 * `visibility`, `posting`, `workspace`, `closing`, `authority`, and `budget` whose `usd_per_trial` and
 * `wall_clock_sec` are the limits and whose other keys become the forum keys `budget.<key>`). The legacy
 * view has no thread types. Throws RuleConfigError naming the file.
 */
export function rulebookViewFromData(raw: unknown, file: string): RulebookView {
	const fail = (problem: string): never => {
		throw new RuleConfigError(`${file}: ${problem}`, file, null);
	};
	if (!isObject(raw)) return fail("the rulebook must be a YAML mapping");
	if (typeof raw.name !== "string" || raw.name.length === 0) fail("`name` must be a non-empty string");
	const description = raw.description ?? "";
	const norms = raw.norms ?? "";
	if (typeof description !== "string") fail("`description` must be a string");
	if (typeof norms !== "string") fail("`norms` must be a string");
	const limit = (section: { readonly [k: string]: unknown }, k: string): number | null => {
		const v = section[k] ?? null;
		if (v !== null && (typeof v !== "number" || !(v > 0))) fail(`${k} must be a positive number or null`);
		return v as number | null;
	};
	if ("forum" in raw || "thread_types" in raw) {
		for (const k of Object.keys(raw)) if (!NEW_SECTIONS.includes(k)) fail(`unknown top-level section ${show(k)} (R-17)`);
		const limits = raw.limits ?? {};
		const forum = raw.forum ?? {};
		const types = raw.thread_types ?? {};
		if (!isObject(limits)) fail("`limits` must be a mapping");
		if (!isObject(forum)) fail("`forum` must be a mapping");
		if (!isObject(types)) fail("`thread_types` must be a mapping");
		for (const k of Object.keys(limits as object)) if (!LIMIT_KEYS.includes(k)) fail(`unknown limit ${show(k)} (R-17)`);
		for (const [k, v] of Object.entries(forum as object)) if (!isScalar(v) && !isObject(v)) fail(`forum.${k}: not a value`);
		for (const [t, v] of Object.entries(types as object)) if (!isObject(v)) fail(`thread_types.${t} must be a mapping`);
		const l = limits as { readonly [k: string]: unknown };
		return {
			name: raw.name as string,
			description: description as string,
			limits: { usd_per_trial: limit(l, "usd_per_trial"), wall_clock_sec: limit(l, "wall_clock_sec") },
			forum: forum as RulebookView["forum"],
			thread_types: types as RulebookView["thread_types"],
			norms: norms as string,
		};
	}
	const forum: { [k: string]: RuleValue } = {};
	let budget: { readonly [k: string]: unknown } = {};
	for (const [k, v] of Object.entries(raw)) {
		if (k === "name" || k === "description" || k === "norms") continue;
		if (k === "budget") {
			if (!isObject(v)) fail("`budget` must be a mapping");
			budget = v as { readonly [k: string]: unknown };
			for (const [bk, bv] of Object.entries(budget)) {
				if (LIMIT_KEYS.includes(bk)) continue;
				if (!isScalar(bv)) fail(`budget.${bk}: not a value`);
				forum[`budget.${bk}`] = bv as RuleValue;
			}
		} else {
			if (!isScalar(v)) fail(`${k}: not a value (legacy rulebooks hold one value per key)`);
			forum[k] = v as RuleValue;
		}
	}
	return {
		name: raw.name as string,
		description: description as string,
		limits: { usd_per_trial: limit(budget, "usd_per_trial"), wall_clock_sec: limit(budget, "wall_clock_sec") },
		forum,
		thread_types: {},
		norms: norms as string,
	};
}

/** Reads and converts a rulebook file (either format). Throws RuleConfigError naming the file. */
export function readRulebookView(file: string): RulebookView {
	let text: string;
	try {
		text = readFileSync(file, "utf8");
	} catch {
		throw new RuleConfigError(`${file}: cannot read the rulebook`, file, null);
	}
	let raw: unknown;
	try {
		raw = parseYaml(text);
	} catch (e) {
		if (e instanceof Error && /Cannot find module/.test(e.message)) throw e;
		throw new RuleConfigError(`${file}: not valid YAML: ${e instanceof Error ? e.message.split("\n")[0] : String(e)}`, file, null);
	}
	return rulebookViewFromData(raw, file);
}

/**
 * Checks a rulebook against the registered rules (R-17 to R-19): every forum-scoped rule key appears under
 * `forum` and every thread_type-only key under each thread type, with a value of its spec; a forum-only key
 * under a thread type is refused. `options` are the kernel options (key to spec): when given, their values
 * are checked the same way and any key that is neither a rule nor an option is refused. Throws
 * RuleConfigError naming the rulebook file and the key.
 */
export function checkRulebookValues(
	rules: readonly RegistryEntry[],
	view: RulebookView,
	file: string,
	options?: { readonly [key: string]: ValueSpec },
): void {
	const fail = (problem: string, key: string): never => {
		throw new RuleConfigError(`${file}: ${problem}`, file, key);
	};
	const specs = new Map<string, { readonly scope: readonly Scope[]; readonly value: ValueSpec }>();
	for (const [k, spec] of Object.entries(options ?? {})) specs.set(k, { scope: ["forum"], value: spec });
	for (const r of rules) specs.set(r.info.key, r.info);
	const check = (where: string, key: string, value: unknown) => {
		const s = specs.get(key);
		if (s === undefined) {
			if (options !== undefined) fail(`${where}.${key}: unknown key (R-17)`, key);
			return;
		}
		const p = valueProblem(s.value, value);
		if (p !== null) fail(`${where}.${key}: ${p} (R-17)`, key);
	};
	for (const r of rules)
		if (r.info.scope.includes("forum") && !Object.hasOwn(view.forum, r.info.key))
			fail(`forum.${r.info.key}: missing (every forum-scoped rule key must be set, R-18)`, r.info.key);
	for (const [k, v] of Object.entries(view.forum)) check("forum", k, v);
	for (const [type, values] of Object.entries(view.thread_types)) {
		for (const r of rules)
			if (!r.info.scope.includes("forum") && !Object.hasOwn(values, r.info.key))
				fail(`thread_types.${type}.${r.info.key}: missing (R-18)`, r.info.key);
		for (const [k, v] of Object.entries(values)) {
			if (THREAD_TYPE_FIELDS.includes(k)) continue;
			const s = specs.get(k);
			if (s !== undefined && !s.scope.includes("thread_type")) fail(`thread_types.${type}.${k}: a forum-only key cannot be set under a thread type (R-19)`, k);
			check(`thread_types.${type}`, k, v);
		}
	}
}

/**
 * `rulebook check` (R-24, Q-M1-7): loads every rule file of the version folder with `load`, builds the
 * registry, reads `rulebook.yaml` and checks its values. Throws RuleConfigError naming the file; the CLI
 * prints its message and exits 2 (K-8).
 */
export function checkVersionDir<R extends RegistryEntry>(
	versionDir: string,
	load: (file: string) => R,
	options?: { readonly [key: string]: ValueSpec },
): { readonly registry: Registry<R>; readonly rulebook: RulebookView } {
	const registry = loadRegistry(versionDir, load);
	const file = join(versionDir, "rulebook.yaml");
	const rulebook = readRulebookView(file);
	checkRulebookValues(registry.rules, rulebook, file, options);
	return { registry, rulebook };
}

/** Hooks that have no actor thread: they always resolve to the forum value (R-7). */
const FORUM_ONLY_HOOKS: readonly string[] = ["trial.start", "trial.end", "plan.submit", "plan.amend", "clock.tick"];

/**
 * The value a rule receives for an event under a rulebook (R-5 to R-8b); undefined when the rule is not
 * called (a thread_type-only rule and an event with no thread, R-8a) or the rulebook has no value for it.
 */
export function resolveValue(
	rule: { readonly key: string; readonly scope: readonly Scope[] },
	event: EventBase<HookName> & { readonly type?: unknown },
	rulebook: RulebookView,
): RuleValue | undefined {
	const forum = rule.scope.includes("forum");
	const fromForum = () => (forum && Object.hasOwn(rulebook.forum, rule.key) ? rulebook.forum[rule.key] : undefined);
	if (FORUM_ONLY_HOOKS.includes(event.hook)) return fromForum();
	const type = event.hook === "thread.create" ? (typeof event.type === "string" ? event.type : null) : (event.thread?.type ?? null);
	if (type === null) return fromForum();
	if (rule.scope.includes("thread_type") && Object.hasOwn(rulebook.thread_types, type)) {
		const values = rulebook.thread_types[type]!;
		if (Object.hasOwn(values, rule.key)) return values[rule.key];
	}
	return fromForum();
}

// ---------------------------------------------------------------------------------------------------------
// Forum v2 version loading (M4 S0 stub; stream A implements W4.2..W4.4, W4.8 parsing, R-25 --set, C-8).
// Named loadForumVersion so it does not clash with manifest.ts `loadVersion` (the manifest/V-2 loader).
// ---------------------------------------------------------------------------------------------------------

/** How the rules run (K-7a; cli.md 5.2), in summary.json's words (`rule_mode`, `rule_modes`). */
export interface RuleModes {
	/** `enforce` (default), `describe_only` (every rule), or `per_rule` (`all=enforce` plus key entries). */
	readonly rule_mode: "enforce" | "describe_only" | "per_rule";
	/** Rule key to `describe_only` for each rule that is described but not run; empty under `enforce`. */
	readonly rule_modes: { readonly [key: string]: "describe_only" };
}

/** The inert default: every rule enforced. */
export const ENFORCE_ALL: RuleModes = { rule_mode: "enforce", rule_modes: {} };

/** A role card `team/<name>.md` (C-5): YAML front matter plus the persona body. */
export interface RoleCard {
	readonly name: string;
	readonly when_to_use: string;
	readonly tools: RoleCardTools;
	readonly thread_types: readonly string[];
	/** The Markdown body after the front matter (the default persona). */
	readonly body: string;
}

/** `playbook/manager.md` and `playbook/member.md`, verbatim (empty string when absent). */
export interface Playbook {
	readonly manager: string;
	readonly member: string;
}

/** A loaded forum version (`--version-dir`), resolved with `--set` and `--rule-mode`. */
export interface ForumVersion<R extends RegistryEntry = RegistryEntry> {
	readonly dir: string;
	readonly registry: Registry<R>;
	/** The resolved rulebook (S-10), `--set` applied, every key present (R-18 completeness). */
	readonly rulebook: RulebookView;
	/** summary.json `rulebook_overrides`: each `--set` key with its parsed value. */
	readonly overrides: { readonly [key: string]: RuleValue };
	readonly ruleModes: RuleModes;
	/** By name, in name order. */
	readonly roleCards: ReadonlyMap<string, RoleCard>;
	readonly playbook: Playbook;
}

/**
 * Load a forum version: rules (with `load`; hooks.ts passes the sandbox loader, K-11), rulebook.yaml checked against
 * them and the kernel options, `--set` overrides (`key=value`, `thread_types.<type>.<key>=value`; YAML scalar
 * values), `--rule-mode` entries (`enforce`, `describe_only`, `all=<mode>`, `<key>=<mode>`), role cards and playbook.
 * Throws RuleConfigError (exit 2) on any configuration error.
 */
export function loadForumVersion<R extends RegistryEntry>(
	_dir: string,
	_opts: { readonly set: readonly string[]; readonly ruleModes: readonly string[]; readonly load: (file: string) => R },
): ForumVersion<R> {
	throw new Error("not implemented (stream A)");
}
