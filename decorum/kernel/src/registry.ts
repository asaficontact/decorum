// The rule registry and the forum version loader (P1 03 R-5 to R-25, C-5/C-8 of 04; P1 02 K-7a, K-8).
//
// Validates rule declarations, discovers a version folder's rule files, rejects duplicate keys, reads the
// rulebook (section 6.1 format only; the legacy format of M1 to M3 is gone) into a RulebookView with the YAML
// 1.1/1.2 ambiguity check, checks every value against its rule or kernel option (R-17 to R-22), applies `--set`
// (R-25), parses `--rule-mode` (K-7a), loads role cards and the playbook, and prints `rulebook complete`. Every
// error is a RuleConfigError whose message starts with the offending file (or flag): the kernel exits 2 on it
// (K-8, Q-M1-7). The kernel options themselves are declared in options.ts and passed in (the rule machinery
// imports only itself and constants.ts).
//
// This module does not import sandbox.ts (K-11: only hooks.ts does). The function that loads one rule file
// is passed in (`load`); the kernel passes the sandbox's loader, the tests may pass a fake.
//
// No bare npm import here: testing.ts imports this module, and testing.ts must type-check without
// node_modules. The YAML parser is loaded with createRequire, only when a rulebook is read.

import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join } from "node:path";
import type { Describe, Enforcement, EventBase, HookName, RoleCardTools, RuleValue, RulebookView, Scope, ScalarValueSpec, ValueSpec } from "./api.ts";
import { HOOKS } from "./api.ts";
import { DESCRIBE_MAX_CHARS, THREAD_TYPES_MAX, TYPE_DESCRIPTION_MAX_CHARS } from "./constants.ts";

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
/** layouts.md 2.2: a key is at most 64 characters. */
const RULE_KEY_MAX_CHARS = 64;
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
	if (k.length > RULE_KEY_MAX_CHARS) fail(`key ${show(k)} is longer than ${RULE_KEY_MAX_CHARS} characters`);
	if (k.split(".").at(-1) === "test") fail(`key ${show(k)}: the last segment may not be "test" (rules/<key>.ts would be a test file; layouts.md 2.2)`);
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
// Rulebooks (section 6; contracts/layouts.md section 2)
// ---------------------------------------------------------------------------------------------------------

/** A kernel option's declaration (section 7): the same `value`, `default` and `describe` fields as a rule. */
export interface KernelOptionDecl {
	readonly key: string;
	readonly scope: readonly Scope[];
	readonly value: ValueSpec;
	readonly default: RuleValue;
	readonly describe: Describe;
}

/** The kernel options as options.ts declares them; a key-to-spec map (forum scope, no default) is still accepted. */
export type KernelOptionTable = readonly KernelOptionDecl[] | { readonly [key: string]: ValueSpec };

/** A cross-key check owned by the kernel (R-22): the offending key and the problem, or null. */
export type CrossCheck = (view: RulebookView) => { readonly key: string; readonly problem: string } | null;

const isDeclList = (t: KernelOptionTable): t is readonly KernelOptionDecl[] => Array.isArray(t);
function optionDecls(t: KernelOptionTable | undefined): readonly KernelOptionDecl[] | undefined {
	if (t === undefined) return undefined;
	if (isDeclList(t)) return t;
	return Object.entries(t).map(([key, value]) => ({ key, scope: ["forum"], value, default: null, describe: {} }));
}

// ---- YAML (layouts.md 2.3): YAML 1.2 core, and no plain scalar that YAML 1.1 reads differently ----

// The yaml package's document API, loaded on first use (see the header: no bare npm import in this module).
interface YamlNode {
	readonly type?: string;
	readonly source?: string;
	readonly value?: unknown;
	readonly key?: unknown;
}
interface YamlModule {
	parseDocument(text: string, options?: object): { readonly errors: readonly { readonly message: string }[]; toJS(): unknown };
	visit(doc: unknown, visitor: { Scalar(key: unknown, node: YamlNode, path: readonly unknown[]): void }): void;
	isPair(x: unknown): boolean;
	parse(text: string): unknown;
}
let yamlModule: YamlModule | null = null;
function yaml(): YamlModule {
	if (yamlModule === null) yamlModule = createRequire(import.meta.url)("yaml") as YamlModule;
	return yamlModule;
}

/** Plain scalars that YAML 1.1 (PyYAML) and YAML 1.2 (the kernel) read differently, with how. */
const YAML_11_12: ReadonlyArray<readonly [RegExp, string]> = [
	[/^(?:y|Y|yes|Yes|YES|n|N|no|No|NO|on|On|ON|off|Off|OFF)$/, "a boolean in YAML 1.1, a string in YAML 1.2"],
	[/^[-+]?0[0-9_]+$/, "an octal number in YAML 1.1, a decimal one in YAML 1.2"],
	[/^[-+]?0b[01_]+$/, "a binary number in YAML 1.1, a string in YAML 1.2"],
	[/^0o[0-7]+$/, "an octal number in YAML 1.2, a string in YAML 1.1"],
	[/^[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+(?:\.[0-9_]*)?$/, "a base-60 number in YAML 1.1, a string in YAML 1.2"],
	[/^[-+]?(?:[0-9][0-9_]*_[0-9_]*|0x[0-9a-fA-F_]*_[0-9a-fA-F_]*)(?:\.[0-9_]*)?$/, "a number in YAML 1.1, a string in YAML 1.2 (it has _)"],
	[/^[-+]?[0-9]+[eE][-+]?[0-9]+$/, "a string in YAML 1.1, a number in YAML 1.2"],
	[/^[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt ]|$)/, "a timestamp in YAML 1.1, a string in YAML 1.2"],
];

/** How YAML 1.1 and 1.2 read the plain (unquoted) scalar `source` differently, or null when they agree. */
export function yamlAmbiguity(source: string): string | null {
	for (const [re, why] of YAML_11_12) if (re.test(source)) return why;
	return null;
}

/**
 * Parses YAML text as YAML 1.2 and refuses a plain scalar that YAML 1.1 reads differently (layouts.md 2.3),
 * naming its key (`prefix` and the mapping keys above it, dot-joined). `where` starts every error message.
 */
function parseYamlChecked(text: string, where: string, file: string | null, prefix = ""): unknown {
	const y = yaml();
	const doc = y.parseDocument(text, { prettyErrors: false });
	if (doc.errors.length > 0) throw new RuleConfigError(`${where}: not valid YAML: ${doc.errors[0]!.message.split("\n")[0]}`, file, null);
	y.visit(doc, {
		Scalar(_key, node, path) {
			if (node.type !== "PLAIN") return;
			const src = node.source ?? String(node.value);
			const why = yamlAmbiguity(src);
			if (why === null) return;
			const keys = path.filter((p) => y.isPair(p)).map((p) => {
				const k = (p as YamlNode).key as YamlNode | null;
				return String(k !== null && typeof k === "object" ? k.value : k);
			});
			const key = [...(prefix ? [prefix] : []), ...keys].join(".") || "(top level)";
			throw new RuleConfigError(
				`${where}: ${key}: the unquoted value ${src} is ${why}; quote it (e.g. "${src}") or write the value meant (layouts.md 2.3)`,
				file,
				key,
			);
		},
	});
	return doc.toJS();
}

/** Reads `file` as YAML with the ambiguity check. Throws RuleConfigError naming the file. */
export function readYamlFile(file: string): unknown {
	let text: string;
	try {
		text = readFileSync(file, "utf8");
	} catch {
		throw new RuleConfigError(`${file}: cannot read the file`, file, null);
	}
	return parseYamlChecked(text, file, file);
}

// ---- structure (section 6.1, R-17, R-20, R-21) ----

const SECTIONS = ["name", "description", "limits", "forum", "thread_types", "norms"];
const REQUIRED_SECTIONS = ["name", "limits", "forum", "thread_types", "norms"];
const LIMIT_KEYS = ["usd_per_trial", "wall_clock_sec"];
/** R-20. */
export const THREAD_TYPE_NAME_PATTERN = /^[a-z][a-z0-9_-]{0,23}$/;
const isScalar = (x: unknown) => x === null || ["string", "number", "boolean"].includes(typeof x);
const isValue = (x: unknown) => isScalar(x) || (isObject(x) && Object.values(x).every(isScalar));

/**
 * A rulebook's parsed YAML data as a RulebookView, checking its structure (section 6.1; layouts.md 2.1): the
 * sections, the limits, one to THREAD_TYPES_MAX thread types with valid names (R-20), each with a description
 * of at most TYPE_DESCRIPTION_MAX_CHARS (R-13) and boolean `auto_open` and `auto_join` (R-18), at most one
 * auto-opened type (R-21). Values are checked against the rules by checkRulebookValues. Throws RuleConfigError
 * naming `file` and the key.
 */
export function rulebookViewFromData(raw: unknown, file: string): RulebookView {
	const fail = (problem: string, key: string | null = null): never => {
		throw new RuleConfigError(`${file}: ${problem}`, file, key);
	};
	if (!isObject(raw)) return fail("the rulebook must be a YAML mapping");
	for (const k of Object.keys(raw)) if (!SECTIONS.includes(k)) fail(`unknown top-level section ${show(k)} (R-17)`, k);
	for (const s of REQUIRED_SECTIONS) if (!Object.hasOwn(raw, s)) fail(`${s}: missing (a required section, section 6.1)`, s);
	if (typeof raw.name !== "string" || raw.name.length === 0) fail("name: must be a non-empty string", "name");
	const description = raw.description ?? "";
	if (typeof description !== "string") fail("description: must be a string", "description");
	if (typeof raw.norms !== "string") fail('norms: must be a string (may be "")', "norms");
	const limits = raw.limits;
	if (!isObject(limits)) return fail("limits: must be a mapping", "limits");
	for (const k of Object.keys(limits)) if (!LIMIT_KEYS.includes(k)) fail(`limits.${k}: unknown limit (R-17)`, `limits.${k}`);
	const limit = (k: string): number | null => {
		if (!Object.hasOwn(limits, k)) fail(`limits.${k}: missing (a number > 0 or null)`, `limits.${k}`);
		const v = limits[k];
		if (v !== null && (typeof v !== "number" || !Number.isFinite(v) || !(v > 0))) fail(`limits.${k}: ${show(v)} is not a number > 0 or null`, `limits.${k}`);
		return v as number | null;
	};
	const forum = raw.forum;
	if (!isObject(forum)) return fail("forum: must be a mapping", "forum");
	for (const [k, v] of Object.entries(forum)) if (!isValue(v)) fail(`forum.${k}: ${show(v)} is not a value (a scalar or a mapping of scalars, R-12)`, k);
	const types = raw.thread_types;
	if (!isObject(types)) return fail("thread_types: must be a mapping", "thread_types");
	const names = Object.keys(types);
	if (names.length === 0) fail("thread_types: at least one thread type is required (R-20)", "thread_types");
	if (names.length > THREAD_TYPES_MAX) fail(`thread_types: ${names.length} thread types, more than ${THREAD_TYPES_MAX} (R-20)`, "thread_types");
	const autoOpened: string[] = [];
	for (const t of names) {
		const where = `thread_types.${t}`;
		if (!THREAD_TYPE_NAME_PATTERN.test(t)) fail(`${where}: ${show(t)} is not a valid thread type name (${THREAD_TYPE_NAME_PATTERN.source}, R-20)`, t);
		const v = types[t];
		if (!isObject(v)) return fail(`${where}: must be a mapping`, t);
		const d = v.description;
		if (d === undefined) fail(`${where}.description: missing (R-18)`, "description");
		if (typeof d !== "string" || d.trim().length === 0) fail(`${where}.description: must be a non-empty string`, "description");
		const chars = [...(d as string)].length;
		if (chars > TYPE_DESCRIPTION_MAX_CHARS) fail(`${where}.description: ${chars} characters, more than ${TYPE_DESCRIPTION_MAX_CHARS} (R-13)`, "description");
		for (const f of ["auto_open", "auto_join"]) {
			if (!Object.hasOwn(v, f)) fail(`${where}.${f}: missing (R-18; a kernel option, true or false)`, f);
			if (typeof v[f] !== "boolean") fail(`${where}.${f}: ${show(v[f])} is not true or false`, f);
		}
		if (v.auto_open === true) autoOpened.push(t);
		for (const [k, x] of Object.entries(v)) if (k !== "description" && !isValue(x)) fail(`${where}.${k}: ${show(x)} is not a value (R-12)`, k);
	}
	if (autoOpened.length > 1) fail(`thread_types: ${autoOpened.join(" and ")} both set auto_open: true; at most one thread type may (R-21)`, "auto_open");
	return {
		name: raw.name as string,
		description: description as string,
		limits: { usd_per_trial: limit("usd_per_trial"), wall_clock_sec: limit("wall_clock_sec") },
		forum: forum as RulebookView["forum"],
		thread_types: types as unknown as RulebookView["thread_types"],
		norms: raw.norms as string,
	};
}

/**
 * Reads and checks the structure of a rulebook file (no rule needed), for the rule-test harness (testing.ts reads
 * `../rulebook.yaml` of a test file). TRANSITIONAL: a base-0-format file (v000-base0's, until the integrator deletes
 * that folder) still reads as the legacy view (no thread types), so its rule tests keep running; the forum path
 * (loadForumVersion, checkVersionDir, completeRulebook, the CLI) refuses that format. Throws RuleConfigError.
 */
export function readRulebookView(file: string): RulebookView {
	const raw = readRulebookData(file);
	if (isObject(raw) && !("forum" in raw) && !("thread_types" in raw) && !("limits" in raw) && "name" in raw) return legacyViewFromData(raw, file);
	return rulebookViewFromData(raw, file);
}

/** The base-0 format as a view (K-12: top-level keys are forum keys, `budget.<key>` for the budget's other keys). */
function legacyViewFromData(raw: { readonly [k: string]: unknown }, file: string): RulebookView {
	const fail = (problem: string): never => {
		throw new RuleConfigError(`${file}: ${problem}`, file, null);
	};
	const forum: { [k: string]: RuleValue } = {};
	let budget: { readonly [k: string]: unknown } = {};
	for (const [k, v] of Object.entries(raw)) {
		if (k === "name" || k === "description" || k === "norms") continue;
		if (k === "budget" && isObject(v)) {
			budget = v;
			for (const [bk, bv] of Object.entries(v)) if (!LIMIT_KEYS.includes(bk)) forum[`budget.${bk}`] = bv as RuleValue;
		} else if (isScalar(v)) forum[k] = v as RuleValue;
		else fail(`${k}: not a value`);
	}
	const limit = (k: string) => (typeof budget[k] === "number" ? (budget[k] as number) : null);
	return {
		name: String(raw.name),
		description: typeof raw.description === "string" ? raw.description : "",
		limits: { usd_per_trial: limit("usd_per_trial"), wall_clock_sec: limit("wall_clock_sec") },
		forum,
		thread_types: {},
		norms: typeof raw.norms === "string" ? raw.norms : "",
	};
}

function readRulebookData(file: string): unknown {
	let text: string;
	try {
		text = readFileSync(file, "utf8");
	} catch {
		throw new RuleConfigError(`${file}: cannot read the rulebook`, file, null);
	}
	return parseYamlChecked(text, file, file);
}

// ---- values against the rules and kernel options (R-17 to R-19, R-22) ----

/**
 * Checks a rulebook against the registered rules (R-17 to R-19): every forum-scoped rule key appears under
 * `forum` and every thread_type-only key under each thread type, with a value of its spec; a forum-only key
 * under a thread type, and a thread_type-only key under `forum`, are refused. `options` are the kernel options:
 * when given, they are checked the same way, and any key that is neither a rule nor an option is refused;
 * `crossCheck` runs the kernel's cross-key checks (R-22). Throws RuleConfigError naming the file and the key.
 */
export function checkRulebookValues(
	rules: readonly RegistryEntry[],
	view: RulebookView,
	file: string,
	options?: KernelOptionTable,
	crossCheck?: CrossCheck,
): void {
	const fail = (problem: string, key: string): never => {
		throw new RuleConfigError(`${file}: ${problem}`, file, key);
	};
	const decls = optionDecls(options);
	const specs = new Map<string, { readonly scope: readonly Scope[]; readonly value: ValueSpec }>();
	for (const o of decls ?? []) specs.set(o.key, o);
	for (const r of rules) {
		if (decls !== undefined && specs.has(r.info.key))
			throw new RuleConfigError(`${r.file ?? r.info.key}: key ${show(r.info.key)} is a kernel option, not a rule key`, r.file, r.info.key);
		specs.set(r.info.key, r.info);
	}
	const check = (where: string, key: string, value: unknown) => {
		const s = specs.get(key);
		if (s === undefined) {
			if (decls !== undefined) fail(`${where}.${key}: unknown key: neither a rule of this version nor a kernel option (R-17)`, key);
			return;
		}
		const p = valueProblem(s.value, value);
		if (p !== null) fail(`${where}.${key}: ${p} (R-17)`, key);
	};
	for (const [k, s] of specs)
		if (s.scope.includes("forum") && !Object.hasOwn(view.forum, k)) fail(`forum.${k}: missing (every forum-scoped key must be set, R-18)`, k);
	for (const [k, v] of Object.entries(view.forum)) {
		const s = specs.get(k);
		if (s !== undefined && !s.scope.includes("forum")) fail(`forum.${k}: a thread-type-only key cannot be set under forum (set it under each thread type)`, k);
		check("forum", k, v);
	}
	for (const [type, values] of Object.entries(view.thread_types)) {
		for (const [k, s] of specs)
			if (!s.scope.includes("forum") && !THREAD_TYPE_FIELDS.includes(k) && !Object.hasOwn(values, k)) fail(`thread_types.${type}.${k}: missing (R-18)`, k);
		for (const [k, v] of Object.entries(values)) {
			if (k === "description") continue;
			const s = specs.get(k);
			if (s !== undefined && !s.scope.includes("thread_type")) fail(`thread_types.${type}.${k}: a forum-only key cannot be set under a thread type (R-19)`, k);
			if (THREAD_TYPE_FIELDS.includes(k) && s === undefined) continue; // auto_open, auto_join without the option table: checked by structure
			check(`thread_types.${type}`, k, v);
		}
	}
	const cross = crossCheck?.(view) ?? null;
	if (cross !== null) fail(`${cross.problem} (R-22)`, cross.key);
}

/**
 * `rulebook check` (R-24, Q-M1-7) without overrides, role cards or rule modes: loads every rule file of the version
 * folder with `load`, builds the registry, reads `rulebook.yaml` and checks its values. Throws RuleConfigError naming
 * the file; the CLI prints its message and exits 2 (K-8). loadForumVersion does all of it.
 */
export function checkVersionDir<R extends RegistryEntry>(
	versionDir: string,
	load: (file: string) => R,
	options?: KernelOptionTable,
	crossCheck?: CrossCheck,
): { readonly registry: Registry<R>; readonly rulebook: RulebookView } {
	const registry = loadRegistry(versionDir, load);
	const file = join(versionDir, "rulebook.yaml");
	const rulebook = rulebookViewFromData(readRulebookData(file), file);
	checkRulebookValues(registry.rules, rulebook, file, options, crossCheck);
	return { registry, rulebook };
}

// ---- scope (R-5 to R-8b) ----

/** Hooks that have no actor thread: they always resolve to the forum value (R-7). */
const FORUM_ONLY_HOOKS: readonly string[] = ["trial.start", "trial.end", "plan.submit", "plan.amend", "clock.tick"];

/**
 * The value a rule receives for an event under a rulebook (R-5 to R-8b); undefined when the rule is not
 * called (a thread_type-only rule and an event with no thread, R-8a) or the rulebook has no value for it.
 * `event.thread` must already be resolved by the bus (R-6: the actor's current task's thread for tool, usage and
 * member hooks, null for the manager). An object value (R-12) is returned as the rulebook holds it.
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

// ---- run-time overrides (R-25) ----

/** One `--set` entry, parsed. `path` is the summary's `rulebook_overrides` key: `<section>.<key>`. */
export interface SetEntry {
	readonly path: string;
	readonly section: "forum" | "limits" | "thread_types";
	/** The thread type, for `thread_types.<type>.<key>`. */
	readonly type: string | null;
	readonly key: string;
	readonly value: RuleValue;
}

/**
 * Parses `--set <section>.<key>=<value>` (R-25): `forum.<key>`, `limits.<key>` or `thread_types.<type>.<key>`; the
 * value is a YAML scalar (or a flow mapping of scalars for an object value), with the YAML 1.1/1.2 ambiguity check.
 * Throws RuleConfigError (exit 2).
 */
export function parseSetEntry(entry: string): SetEntry {
	const fail = (problem: string): never => {
		throw new RuleConfigError(`--set ${entry}: ${problem}`, null, null);
	};
	const eq = entry.indexOf("=");
	if (eq < 0) fail("expected <section>.<key>=<value>, e.g. forum.team.max=4");
	const path = entry.slice(0, eq).trim();
	const text = entry.slice(eq + 1).trim();
	let section: SetEntry["section"];
	let type: string | null = null;
	let key: string;
	const tt = /^thread_types\.([^.]+)\.(.+)$/.exec(path);
	if (tt !== null) {
		section = "thread_types";
		type = tt[1]!;
		key = tt[2]!;
		if (!THREAD_TYPE_NAME_PATTERN.test(type)) fail(`${show(type)} is not a valid thread type name (R-20)`);
		if (key !== "description" && !RULE_KEY_PATTERN.test(key)) fail(`${show(key)} is not a key`);
	} else {
		const m = /^(forum|limits)\.(.+)$/.exec(path);
		if (m === null) return fail("only forum.<key>, thread_types.<type>.<key> and limits.<key> can be set (R-25)");
		section = m[1] as "forum" | "limits";
		key = m[2]!;
		if (!RULE_KEY_PATTERN.test(key)) fail(`${show(key)} is not a key`);
	}
	if (text === "") fail("no value (write null for null)");
	const value = parseYamlChecked(text, `--set ${entry}`, null, path);
	if (!isValue(value)) fail(`${show(value)} is not a value (a scalar, or a {field: value} mapping for an object value)`);
	return { path, section, type, key, value: value as RuleValue };
}

/** Parsed rulebook data with the `--set` entries applied; `overrides` for summary.json (`rulebook_overrides`). */
export function applyOverrides(raw: unknown, entries: readonly string[], file: string): { readonly data: unknown; readonly overrides: { readonly [path: string]: RuleValue } } {
	if (entries.length === 0) return { data: raw, overrides: {} };
	if (!isObject(raw)) throw new RuleConfigError(`${file}: the rulebook must be a YAML mapping`, file, null);
	const data = structuredClone(raw) as { [k: string]: unknown };
	const overrides: { [path: string]: RuleValue } = {};
	for (const entry of entries) {
		const s = parseSetEntry(entry);
		if (Object.hasOwn(overrides, s.path) && JSON.stringify(overrides[s.path]) !== JSON.stringify(s.value))
			throw new RuleConfigError(`--set ${entry}: ${s.path} is set twice with different values`, null, s.key);
		overrides[s.path] = s.value;
		const sectionOf = (name: string): { [k: string]: unknown } => {
			if (!isObject(data[name])) data[name] = {};
			return data[name] as { [k: string]: unknown };
		};
		if (s.section === "thread_types") {
			const types = sectionOf("thread_types");
			if (!isObject(types[s.type!])) types[s.type!] = {};
			(types[s.type!] as { [k: string]: unknown })[s.key] = s.value;
		} else sectionOf(s.section)[s.key] = s.value;
	}
	const shown = Object.entries(overrides).map(([p, v]) => `${p}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ");
	const description = typeof data.description === "string" ? data.description : "";
	data.description = `${description ? `${description} ` : ""}(set for this run: ${shown})`;
	return { data, overrides };
}

// ---- rule modes (K-7a; cli.md 5.2) ----

/** How the rules run (K-7a; cli.md 5.2), in summary.json's words (`rule_mode`, `rule_modes`). */
export interface RuleModes {
	/** `enforce` (default), `describe_only` (every rule), or `per_rule` (`all=enforce` plus key entries). */
	readonly rule_mode: "enforce" | "describe_only" | "per_rule";
	/** Rule key to `describe_only` for each rule that is described but not run; empty under `enforce`. */
	readonly rule_modes: { readonly [key: string]: "describe_only" };
}

/** The inert default: every rule enforced. */
export const ENFORCE_ALL: RuleModes = Object.freeze({ rule_mode: "enforce", rule_modes: Object.freeze({}) });

/**
 * `--rule-mode` entries (K-7a): `enforce` / `all=enforce` (the default), `describe_only` / `all=describe_only`
 * (every rule key of the version), `<rule-key>=describe_only` (repeatable). `all=silent` is P2 and refused; so are
 * an unknown rule key, a kernel option key, `all=enforce` with `all=describe_only`, and any other form. Throws
 * RuleConfigError (exit 2).
 */
export function parseRuleModes(entries: readonly string[], ruleKeys: readonly string[], optionKeys: readonly string[] = []): RuleModes {
	const fail = (entry: string, problem: string): never => {
		throw new RuleConfigError(`--rule-mode ${entry}: ${problem}`, null, null);
	};
	const forms = "all=enforce, all=describe_only or <rule-key>=describe_only (K-7a)";
	let all: "enforce" | "describe_only" | null = null;
	const keys = new Set<string>();
	for (const raw of entries) {
		const e = raw.trim();
		const entry = e === "enforce" || e === "describe_only" ? `all=${e}` : e;
		const eq = entry.indexOf("=");
		if (eq < 0) fail(raw, `expected ${forms}`);
		const target = entry.slice(0, eq);
		const mode = entry.slice(eq + 1);
		if (target === "all") {
			if (mode === "silent") fail(raw, "the silent mode is not available in phase 1 (P2)");
			if (mode !== "enforce" && mode !== "describe_only") fail(raw, `expected ${forms}`);
			if (all !== null && all !== mode) fail(raw, "all=enforce and all=describe_only cannot be combined");
			all = mode as "enforce" | "describe_only";
			continue;
		}
		if (mode !== "describe_only") fail(raw, `a single rule can only be set to describe_only; expected ${forms}`);
		if (optionKeys.includes(target)) fail(raw, `${show(target)} is a kernel option; only a rule can be made describe-only (K-7a)`);
		if (!ruleKeys.includes(target)) fail(raw, `the version has no rule ${show(target)} (unknown rule key, K-7a)`);
		keys.add(target);
	}
	const map = (ks: Iterable<string>) => Object.fromEntries([...ks].sort().map((k) => [k, "describe_only" as const]));
	if (all === "describe_only") return { rule_mode: "describe_only", rule_modes: map(ruleKeys) };
	if (keys.size === 0) return { rule_mode: "enforce", rule_modes: {} };
	return { rule_mode: "per_rule", rule_modes: map(keys) };
}

// ---- role cards and playbook (C-5, C-8) ----

/** A role card `team/<name>.md` (C-5): YAML front matter plus the persona body. */
export interface RoleCard {
	readonly name: string;
	readonly when_to_use: string;
	readonly tools: RoleCardTools;
	readonly thread_types: readonly string[];
	/** The Markdown body after the front matter (the default persona), trimmed. */
	readonly body: string;
}

/** `playbook/manager.md` and `playbook/member.md`, verbatim (empty string when absent). */
export interface Playbook {
	readonly manager: string;
	readonly member: string;
}

const ROLE_CARD_FIELDS = ["name", "when_to_use", "tools", "thread_types"];
const ROLE_CARD_TOOLS: readonly string[] = ["inherit", "no_edit"];
const ROLE_CARD_NAME = /^[a-z][a-z0-9_-]{0,23}$/;

/**
 * Parses a role card (C-5): front matter between `---` lines with `name` (the file's base name), `when_to_use`
 * (non-empty), `tools` (`inherit` or `no_edit`; default `inherit`) and `thread_types` (thread types of the
 * rulebook; default none), then the persona. Anything else is a configuration error (C-8) naming the file.
 */
export function parseRoleCard(text: string, file: string, threadTypes: readonly string[]): RoleCard {
	const fail = (problem: string, key: string | null = null): never => {
		throw new RuleConfigError(`${file}: ${problem} (C-8)`, file, key);
	};
	const m = /^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n([\s\S]*))?$/.exec(text);
	if (m === null) return fail("a role card starts with YAML front matter between two --- lines");
	let fm: unknown;
	try {
		fm = parseYamlChecked(m[1]!, file, file);
	} catch (e) {
		if (e instanceof RuleConfigError) throw new RuleConfigError(`${e.message} (C-8)`, file, e.key);
		throw e;
	}
	if (!isObject(fm)) return fail("the front matter must be a YAML mapping");
	for (const k of Object.keys(fm)) if (!ROLE_CARD_FIELDS.includes(k)) fail(`unknown front matter field ${show(k)} (${ROLE_CARD_FIELDS.join(", ")})`, k);
	const expected = basename(file).replace(/\.md$/, "");
	if (typeof fm.name !== "string" || !ROLE_CARD_NAME.test(fm.name)) fail(`name: ${show(fm.name)} is not a card name (${ROLE_CARD_NAME.source})`, "name");
	if (fm.name !== expected) fail(`name: ${show(fm.name)} does not match the file name (expected ${show(expected)})`, "name");
	if (typeof fm.when_to_use !== "string" || fm.when_to_use.trim().length === 0) fail("when_to_use: must be a non-empty string", "when_to_use");
	const tools = fm.tools ?? "inherit";
	if (typeof tools !== "string" || !ROLE_CARD_TOOLS.includes(tools)) fail(`tools: ${show(tools)} is not one of ${ROLE_CARD_TOOLS.join(", ")}`, "tools");
	const tt = fm.thread_types ?? [];
	if (!Array.isArray(tt) || !tt.every((t) => typeof t === "string")) return fail("thread_types: must be a list of thread type names", "thread_types");
	for (const t of tt as string[]) if (!threadTypes.includes(t)) fail(`thread_types: ${show(t)} is not a thread type of the rulebook (${threadTypes.join(", ")})`, "thread_types");
	return {
		name: fm.name as string,
		when_to_use: (fm.when_to_use as string).trim(),
		tools: tools as RoleCardTools,
		thread_types: [...(tt as string[])],
		body: (m[2] ?? "").trim(),
	};
}

/** Every `team/*.md` of a version folder, parsed (C-5, C-8), by name in name order; empty without `team/`. */
export function loadRoleCards(versionDir: string, threadTypes: readonly string[]): ReadonlyMap<string, RoleCard> {
	const dir = join(versionDir, "team");
	if (!existsSync(dir)) return new Map();
	const cards = new Map<string, RoleCard>();
	for (const n of readdirSync(dir).filter((x) => x.endsWith(".md")).sort()) {
		const file = join(dir, n);
		cards.set(n.replace(/\.md$/, ""), parseRoleCard(readFileSync(file, "utf8"), file, threadTypes));
	}
	return cards;
}

/** `playbook/manager.md` and `playbook/member.md` of a version folder, verbatim ("" when absent). */
export function loadPlaybook(versionDir: string): Playbook {
	const read = (name: string) => {
		const file = join(versionDir, "playbook", name);
		return existsSync(file) ? readFileSync(file, "utf8") : "";
	};
	return { manager: read("manager.md"), member: read("member.md") };
}

// ---- the forum version (`--version-dir`, `--set`, `--rule-mode`) ----

/** A loaded forum version (`--version-dir`), resolved with `--set` and `--rule-mode`. */
export interface ForumVersion<R extends RegistryEntry = RegistryEntry> {
	readonly dir: string;
	readonly registry: Registry<R>;
	/** The resolved rulebook (S-10), `--set` applied, every key present (R-18 completeness). */
	readonly rulebook: RulebookView;
	/** summary.json `rulebook_overrides`: each `--set` key (`<section>.<key>`) with its parsed value. */
	readonly overrides: { readonly [key: string]: RuleValue };
	readonly ruleModes: RuleModes;
	/** By name, in name order. */
	readonly roleCards: ReadonlyMap<string, RoleCard>;
	readonly playbook: Playbook;
}

/** What loadForumVersion needs besides the folder. */
export interface ForumVersionOptions<R extends RegistryEntry> {
	/** `--set` entries, as given (`forum.<key>=v`, `thread_types.<type>.<key>=v`, `limits.<key>=v`). */
	readonly set: readonly string[];
	/** `--rule-mode` entries, as given. */
	readonly ruleModes: readonly string[];
	/** Loads one rule file (hooks.ts passes the sandbox loader; K-11 keeps registry.ts off sandbox.ts). */
	readonly load: (file: string) => R;
	/** The kernel options (options.ts `KERNEL_OPTIONS`; spread options.ts `KERNEL_CONFIG`). Required. */
	readonly options?: KernelOptionTable;
	/** The kernel's cross-key checks (options.ts `crossKeyProblem`, R-22). */
	readonly crossCheck?: CrossCheck;
}

/**
 * Load a forum version: rules (with `load`), rulebook.yaml checked for structure, YAML ambiguity, completeness and
 * values against the rules and the kernel options (R-17 to R-22), `--set` overrides applied first and validated
 * like the file (R-25), `--rule-mode` entries (K-7a), role cards (C-5, C-8) and playbook. Throws RuleConfigError
 * (exit 2) on any configuration error. Pass `...KERNEL_CONFIG` from options.ts (registry.ts cannot import it).
 */
export function loadForumVersion<R extends RegistryEntry>(dir: string, opts: ForumVersionOptions<R>): ForumVersion<R> {
	if (opts.options === undefined) throw new Error("loadForumVersion: pass the kernel options (spread options.ts KERNEL_CONFIG into the options)");
	const registry = loadRegistry(dir, opts.load);
	const file = join(dir, "rulebook.yaml");
	const { data, overrides } = applyOverrides(readRulebookData(file), opts.set, file);
	const label = opts.set.length > 0 ? `${file} (with --set ${opts.set.join(" ")})` : file;
	const rulebook = rulebookViewFromData(data, label);
	checkRulebookValues(registry.rules, rulebook, label, opts.options, opts.crossCheck);
	const optionKeys = (optionDecls(opts.options) ?? []).map((o) => o.key);
	const ruleModes = parseRuleModes(opts.ruleModes, registry.rules.map((r) => r.info.key), optionKeys);
	const roleCards = loadRoleCards(dir, Object.keys(rulebook.thread_types));
	return { dir, registry, rulebook, overrides, ruleModes, roleCards, playbook: loadPlaybook(dir) };
}

// ---- rulebook complete (R-24) ----

/** A YAML scalar or flow mapping for `v`, quoted whenever plain would not read back as the same value. */
function yamlValue(v: unknown): string {
	if (v === null || v === undefined) return "null";
	if (typeof v === "boolean" || typeof v === "number") return String(v);
	if (typeof v === "string") {
		const plain = /^[A-Za-z_][A-Za-z0-9_.-]*$/.test(v) && yamlAmbiguity(v) === null && yaml().parse(v) === v;
		return plain ? v : JSON.stringify(v);
	}
	if (isObject(v)) return `{ ${Object.entries(v).map(([k, x]) => `${k}: ${yamlValue(x)}`).join(", ")} }`;
	return JSON.stringify(v);
}

const byKey = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/** A resolved rulebook as YAML in canonical order (R-24): sections as in 6.1, forum keys sorted, each thread type in rulebook order with its fields first. */
export function rulebookYaml(view: RulebookView): string {
	const lines = [`name: ${yamlValue(view.name)}`];
	if (view.description !== "") lines.push(`description: ${JSON.stringify(view.description)}`);
	lines.push("", "limits:", `  usd_per_trial: ${yamlValue(view.limits.usd_per_trial)}`, `  wall_clock_sec: ${yamlValue(view.limits.wall_clock_sec)}`);
	lines.push("", "forum:");
	for (const k of Object.keys(view.forum).sort(byKey)) lines.push(`  ${k}: ${yamlValue(view.forum[k])}`);
	lines.push("", "thread_types:");
	for (const [t, values] of Object.entries(view.thread_types)) {
		lines.push(`  ${t}:`, `    description: ${JSON.stringify(values.description)}`, `    auto_open: ${values.auto_open}`, `    auto_join: ${values.auto_join}`);
		for (const k of Object.keys(values).filter((x) => !["description", "auto_open", "auto_join"].includes(x)).sort(byKey)) lines.push(`    ${k}: ${yamlValue(values[k])}`);
	}
	lines.push("", `norms: ${JSON.stringify(view.norms)}`);
	return lines.join("\n") + "\n";
}

/**
 * `rulebook complete` (R-24): the version's rulebook with every missing key filled from its rule's or kernel option's
 * default (forum keys under `forum`, thread_type-only keys and `auto_open`/`auto_join` under each thread type, and
 * `norms` ""), checked like `rulebook check`, printed in canonical order. Keys present keep their values. A
 * missing `name`, `limits` or thread type `description` has no default and stays an error.
 */
export function completeRulebook<R extends RegistryEntry>(dir: string, opts: Omit<ForumVersionOptions<R>, "set" | "ruleModes">): string {
	if (opts.options === undefined) throw new Error("completeRulebook: pass the kernel options (spread options.ts KERNEL_CONFIG into the options)");
	const registry = loadRegistry(dir, opts.load);
	const file = join(dir, "rulebook.yaml");
	const raw = readRulebookData(file);
	if (!isObject(raw)) throw new RuleConfigError(`${file}: the rulebook must be a YAML mapping`, file, null);
	const data = structuredClone(raw) as { [k: string]: unknown };
	const decls: { readonly key: string; readonly scope: readonly Scope[]; readonly default: RuleValue }[] = [
		...(optionDecls(opts.options) ?? []),
		...registry.rules.map((r) => r.info),
	];
	if (data.forum === undefined || data.forum === null) data.forum = {};
	if (isObject(data.forum)) {
		const forum = data.forum as { [k: string]: unknown };
		for (const d of decls) if (d.scope.includes("forum") && !Object.hasOwn(forum, d.key)) forum[d.key] = d.default;
	}
	if (isObject(data.thread_types))
		for (const values of Object.values(data.thread_types as { [k: string]: unknown })) {
			if (!isObject(values)) continue;
			const v = values as { [k: string]: unknown };
			for (const d of decls) if (!d.scope.includes("forum") && !Object.hasOwn(v, d.key)) v[d.key] = d.default;
		}
	if (data.norms === undefined) data.norms = "";
	const view = rulebookViewFromData(data, file);
	checkRulebookValues(registry.rules, view, file, opts.options, opts.crossCheck);
	return rulebookYaml(view);
}
