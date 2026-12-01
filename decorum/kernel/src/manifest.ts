// Version folders (V-1, V-2, V-4; W3.1): the entry check, manifest.json parsing against the semantics of
// decorum/evolver/contracts/manifest.schema.json, the api_version check and the kernel-hash warning.
//
// The checks are pure functions over parsed values; loadVersion() is the one function that reads the folder, for the
// kernel's `--version-dir` loader. Every refusal is a VersionError: a configuration error, exit 2 (Q-M3-1). A
// kernel-hash mismatch is a warning, never a refusal (V-4; the check gate is what enforces equality).

import { lstatSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { API_VERSION } from "./api.ts";
import { hashKernel, hashVersion } from "./hash.ts";

/** A version folder that cannot be run: a configuration error (exit 2), the message names the reason. */
export class VersionError extends Error {}

/** The five entries of a version folder and their kinds (layouts.md 1.1); no other top-level entry is allowed. */
export const VERSION_FOLDER_ENTRIES = {
	"rulebook.yaml": "file",
	rules: "folder",
	playbook: "folder",
	team: "folder",
	"manifest.json": "file",
} as const satisfies Record<string, "file" | "folder">;

/** API versions this kernel runs (V-4): only the one in api.ts. */
export const SUPPORTED_API_VERSIONS: readonly number[] = [API_VERSION];

/**
 * Versions besides `v000-base` whose manifest may have a null parent. `v000-base0` (W1.6 to W4.14) is the root of
 * phase 1 until `v000-base` exists and is outside the frozen contract until it is deleted (contracts CHANGELOG
 * item 19): the schema allows a null parent only for `v000-base`, so without this exception the kernel could not run
 * the only version there is. Remove with `v000-base0` in W4.14.
 */
export const LEGACY_ROOT_VERSIONS: readonly string[] = ["v000-base0"];

export interface ManifestChange {
	component: "rule" | "rulebook" | "thread_type";
	key: string;
	what: string;
	why: string;
}

export interface ManifestScore {
	dataset: string;
	mode: "forum" | "single" | "vote" | "peer-review";
	rule_mode: "enforce" | "describe_only" | "per_rule";
	rule_modes: Record<string, "describe_only">;
	attempts: number;
	pass_rates: (number | null)[];
	mean: number | null;
	cost_usd: number;
	results_path: string;
}

/** manifest.json (V-2; layouts.md section 3). */
export interface Manifest {
	name: string;
	parent: string | null;
	parent_sha256: string | null;
	created_at: string;
	api_version: number;
	kernel_sha256: string;
	summary: string;
	changes: ManifestChange[];
	scores: ManifestScore[];
}

const VERSION_NAME = /^(v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+)$/;
const SHA256 = /^[0-9a-f]{64}$/;
const UTC_TIME = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$/;
const DATASET_REF = /^[a-z0-9][a-z0-9-]{0,47}@[0-9a-f]{12}$/;
const MANIFEST_KEYS = ["name", "parent", "parent_sha256", "created_at", "api_version", "kernel_sha256", "summary", "changes", "scores"];
const CHANGE_KEYS = ["component", "key", "what", "why"];
const SCORE_KEYS = ["dataset", "mode", "rule_mode", "rule_modes", "attempts", "pass_rates", "mean", "cost_usd", "results_path"];

const isObject = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);
const isString = (x: unknown): x is string => typeof x === "string";
const isInteger = (x: unknown): x is number => typeof x === "number" && Number.isInteger(x);
const isRate = (x: unknown): boolean => typeof x === "number" && Number.isFinite(x) && x >= 0 && x <= 1;

/** Members missing from or not allowed in an object (`required` and `additionalProperties: false`). */
function keyProblems(o: Record<string, unknown>, keys: readonly string[], where: string): string[] {
	const out: string[] = [];
	for (const k of keys) if (!(k in o)) out.push(`${where}: missing "${k}"`);
	for (const k of Object.keys(o)) if (!keys.includes(k)) out.push(`${where}: unknown member "${k}"`);
	return out;
}

function changeProblems(c: unknown, where: string): string[] {
	if (!isObject(c)) return [`${where}: must be an object`];
	const out = keyProblems(c, CHANGE_KEYS, where);
	if ("component" in c && !["rule", "rulebook", "thread_type"].includes(c.component as string))
		out.push(`${where}.component: must be rule, rulebook or thread_type`);
	for (const k of ["key", "what", "why"]) if (k in c && !(isString(c[k]) && c[k].length >= 1)) out.push(`${where}.${k}: must be a non-empty string`);
	return out;
}

function scoreProblems(s: unknown, where: string): string[] {
	if (!isObject(s)) return [`${where}: must be an object`];
	const out = keyProblems(s, SCORE_KEYS, where);
	const bad = (k: string, what: string) => k in s && out.push(`${where}.${k}: ${what}`);
	if (!(isString(s.dataset) && DATASET_REF.test(s.dataset))) bad("dataset", "must be <slug>@<12 hex>");
	if (!["forum", "single", "vote", "peer-review"].includes(s.mode as string)) bad("mode", "must be forum, single, vote or peer-review");
	if (!["enforce", "describe_only", "per_rule"].includes(s.rule_mode as string)) bad("rule_mode", "must be enforce, describe_only or per_rule");
	if (!(isObject(s.rule_modes) && Object.values(s.rule_modes).every((v) => v === "describe_only")))
		bad("rule_modes", "must be a map of rule key to describe_only");
	if (!(isInteger(s.attempts) && s.attempts >= 1)) bad("attempts", "must be an integer >= 1");
	if (!(Array.isArray(s.pass_rates) && s.pass_rates.length >= 1 && s.pass_rates.every((r) => r === null || isRate(r))))
		bad("pass_rates", "must be a non-empty list of numbers in [0, 1] or null");
	if (!(s.mean === null || isRate(s.mean))) bad("mean", "must be a number in [0, 1] or null");
	if (!(typeof s.cost_usd === "number" && Number.isFinite(s.cost_usd) && s.cost_usd >= 0)) bad("cost_usd", "must be a number >= 0");
	if (!(isString(s.results_path) && s.results_path.length >= 1)) bad("results_path", "must be a non-empty string");
	return out;
}

/**
 * Every way `value` breaks manifest.schema.json (empty when it is a valid manifest), with the one exception of
 * LEGACY_ROOT_VERSIONS: such a version may have a null parent and parent_sha256 (both null, or neither).
 */
export function manifestProblems(value: unknown): string[] {
	if (!isObject(value)) return ["manifest: must be a JSON object"];
	const m = value;
	const out = keyProblems(m, MANIFEST_KEYS, "manifest");
	const bad = (k: string, what: string) => k in m && out.push(`manifest.${k}: ${what}`);
	if (!(isString(m.name) && VERSION_NAME.test(m.name))) bad("name", "must match v[0-9]{3}-[a-z0-9-]+ or c-[a-z0-9-]+");
	// allOf/if-then-else: v000-base has a null parent and parent_sha256; every other version has both.
	const root = m.name === "v000-base";
	const legacyRoot = isString(m.name) && LEGACY_ROOT_VERSIONS.includes(m.name) && m.parent === null && m.parent_sha256 === null;
	if (root || legacyRoot) {
		if (m.parent !== null) bad("parent", `must be null for ${m.name}`);
		if (m.parent_sha256 !== null) bad("parent_sha256", `must be null for ${m.name}`);
	} else {
		if (!(isString(m.parent) && VERSION_NAME.test(m.parent))) bad("parent", "must be a version name (null only for v000-base)");
		if (!(isString(m.parent_sha256) && SHA256.test(m.parent_sha256))) bad("parent_sha256", "must be 64 lowercase hex (null only for v000-base)");
	}
	if (!(isString(m.created_at) && UTC_TIME.test(m.created_at))) bad("created_at", "must be ISO 8601 UTC with a Z suffix");
	if (!(isInteger(m.api_version) && m.api_version >= 1)) bad("api_version", "must be an integer >= 1");
	if (!(isString(m.kernel_sha256) && SHA256.test(m.kernel_sha256))) bad("kernel_sha256", "must be 64 lowercase hex");
	if (!isString(m.summary)) bad("summary", "must be a string");
	if (!Array.isArray(m.changes)) bad("changes", "must be a list");
	else m.changes.forEach((c, i) => out.push(...changeProblems(c, `manifest.changes[${i}]`)));
	if (!Array.isArray(m.scores)) bad("scores", "must be a list");
	else m.scores.forEach((s, i) => out.push(...scoreProblems(s, `manifest.scores[${i}]`)));
	return out;
}

/** Parse the text of a manifest.json; a JSON or schema error is a VersionError naming every problem. */
export function parseManifest(text: string, source = "manifest.json"): Manifest {
	let value: unknown;
	try {
		value = JSON.parse(text);
	} catch (e) {
		throw new VersionError(`${source}: not valid JSON: ${(e as Error).message}`);
	}
	const problems = manifestProblems(value);
	if (problems.length) throw new VersionError(`${source} does not match manifest.schema.json:\n  ${problems.join("\n  ")}`);
	return value as Manifest;
}

/** V-4: refuse a version written for an API this kernel does not support. */
export function checkApiVersion(m: Manifest, supported: readonly number[] = SUPPORTED_API_VERSIONS): void {
	if (!supported.includes(m.api_version))
		throw new VersionError(`version ${m.name} needs api_version ${m.api_version}; this kernel supports ${supported.join(", ")}.`);
}

/** V-4: the warning when the version was checked against another kernel, or null when the hashes are equal. */
export function kernelHashWarning(m: Manifest, runningKernelSha256: string): string | null {
	if (m.kernel_sha256 === runningKernelSha256) return null;
	return `warning: version ${m.name} was checked against kernel ${m.kernel_sha256.slice(0, 12)}, this kernel is ${runningKernelSha256.slice(0, 12)}; running it anyway.`;
}

/** V-1: problems with a folder's top-level entries, given each entry's name and kind (a symbolic link is "link"). */
export function versionEntryProblems(entries: readonly { name: string; kind: "file" | "folder" | "link" | "other" }[]): string[] {
	const out: string[] = [];
	const seen = new Map(entries.map((e) => [e.name, e.kind]));
	for (const [name, kind] of Object.entries(VERSION_FOLDER_ENTRIES)) {
		const got = seen.get(name);
		if (got === undefined) out.push(`missing ${name}`);
		else if (got === "link") out.push(`${name} is a symbolic link`);
		else if (got !== kind) out.push(`${name} must be a ${kind}`);
	}
	for (const e of entries) if (!(e.name in VERSION_FOLDER_ENTRIES)) out.push(`unknown entry ${e.name} (a version folder holds only ${Object.keys(VERSION_FOLDER_ENTRIES).join(", ")})`);
	return out;
}

export interface LoadedVersion {
	dir: string;
	manifest: Manifest;
	/** `hash version` of the folder. */
	sha256: string;
	/** Warnings to print on standard error (the kernel-hash mismatch); the version runs anyway. */
	warnings: string[];
}

/**
 * Load a version folder for `run --version-dir` (Q-M3-1): the entries (V-1), manifest.json (V-2), api_version (V-4),
 * `hash version` (which refuses symbolic links anywhere), and the kernel-hash warning. `kernelSha256` is the running
 * kernel's hash (default: `hash kernel` of this tree).
 */
export function loadVersion(dir: string, kernelSha256?: string): LoadedVersion {
	const kindOf = (p: string) => {
		const st = lstatSync(p);
		return st.isSymbolicLink() ? "link" : st.isFile() ? "file" : st.isDirectory() ? "folder" : "other";
	};
	let names: string[];
	try {
		if (kindOf(dir) !== "folder") throw new VersionError(`--version-dir ${dir} is not a folder.`);
		names = readdirSync(dir);
	} catch (e) {
		if (e instanceof VersionError) throw e;
		throw new VersionError(`--version-dir ${dir}: ${(e as Error).message}`);
	}
	const problems = versionEntryProblems(names.map((name) => ({ name, kind: kindOf(join(dir, name)) })));
	if (problems.length) throw new VersionError(`version folder ${dir} is not valid:\n  ${problems.join("\n  ")}`);
	const manifest = parseManifest(readFileSync(join(dir, "manifest.json"), "utf8"), join(dir, "manifest.json"));
	checkApiVersion(manifest);
	let sha256: string;
	try {
		sha256 = hashVersion(dir);
	} catch (e) {
		throw new VersionError(`version folder ${dir}: ${(e as Error).message}`);
	}
	const warning = kernelHashWarning(manifest, kernelSha256 ?? hashKernel());
	return { dir, manifest, sha256, warnings: warning ? [warning] : [] };
}
