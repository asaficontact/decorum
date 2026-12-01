// The (hook, effect) coverage collector and its report (W4.9; Q-M4-13 with the integrator).
//
// Collecting: a test process started with `--import ./test/coverage-preload.ts` and DECORUM_COVERAGE_DIR set wraps
// `ForumRuntime.prototype.run`: every forum trial it runs gets an observer on its hook bus (`HookBus.observe`,
// once per handler evaluation, probes included) and, when the trial ends, its trace event kinds (`forum.jsonl`), the
// rulebook values in force (`summary.json` `rulebook`), its tool calls with errors and its rule error codes are
// read. Tests that drive a bus directly can call `observeBus` themselves. Each process writes one JSON file into
// the directory when it exits.
//
// Reporting: `requirements()` lists what the suite must cover, from the sources of truth (api.ts HOOKS and
// EFFECTS, contracts/hook-effects.json, the v000-base rules' value specs, the kernel options, test/trace.schema.json
// and contracts/hook-status.md), so a hook, value or event kind added without a test fails the report.
// `missing(coverage, requirements)` lists the gaps.
//
// CLI: `node test/coverage-report.ts --run` runs the suite (every test file but the mutation and coverage tests,
// GOLDEN_PROCS-friendly concurrency 2) with collection on, then prints the report and exits 1 on any gap;
// `node test/coverage-report.ts <dir>` reports an earlier collection.

import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import type { EffectName, HookName, RuleValue, ValueSpec } from "../src/api.ts";
import { EFFECTS, HOOKS } from "../src/api.ts";
import { FORUM_LOG_FILE, SUMMARY_FILE } from "../src/constants.ts";
import { valuesOfSpec } from "../src/registry.ts";
import { loadRuleFile, valuesOf } from "../src/testing.ts";

export const COVERAGE_DIR_ENV = "DECORUM_COVERAGE_DIR";
const KERNEL_DIR = join(import.meta.dirname, "..");
const DECORUM_DIR = join(KERNEL_DIR, "..");
const BASE_VERSION = join(DECORUM_DIR, "versions", "v000-base");
const HOOK_EFFECTS_FILE = join(DECORUM_DIR, "evolver", "contracts", "hook-effects.json");
const HOOK_STATUS_FILE = join(DECORUM_DIR, "evolver", "contracts", "hook-status.md");
const TRACE_SCHEMA_FILE = join(KERNEL_DIR, "test", "trace.schema.json");

// ---------------------------------------------------------------------------------------------------------
// What a collection holds
// ---------------------------------------------------------------------------------------------------------

/** One collection, merged over processes. Every entry is a string key so the files merge as sets. */
export interface Coverage {
	/** `<hook> <effect>` applied: returned and accepted (an accepted effect discarded for another reason is not counted). */
	applied: string[];
	/** `<hook> <effect>` discarded because the hook does not accept it (F-11). */
	discarded: string[];
	/** `<rule key> <JSON value>` a handler was called with. */
	evaluated: string[];
	/** `<key> <JSON value>` in force in a trial's resolved rulebook (forum keys, and every thread type's keys). */
	inForce: string[];
	/** Tools called, and tools that returned an error (a ToolCallRecord with is_error). */
	tools: string[];
	toolErrors: string[];
	/** Trace event kinds written to a forum.jsonl. */
	kinds: string[];
	/** Rule error codes seen by an observer. */
	ruleErrorCodes: string[];
	/** Forum trials observed. */
	trials: number;
}

export const emptyCoverage = (): Coverage => ({ applied: [], discarded: [], evaluated: [], inForce: [], tools: [], toolErrors: [], kinds: [], ruleErrorCodes: [], trials: 0 });

const HOOK_EFFECTS = (): { readonly [hook: string]: readonly string[] } => JSON.parse(readFileSync(HOOK_EFFECTS_FILE, "utf8")).hooks;

/** F-1: allow is accepted by every hook; otherwise the hook table decides. */
export function accepts(hook: string, effect: string, table = HOOK_EFFECTS()): boolean {
	return effect === "allow" || (table[hook] ?? []).includes(effect);
}

/** A HookObservation (hooks.ts), as much of it as the collector reads. */
export interface ObservationLike {
	readonly hook: string;
	readonly rule: string;
	readonly value: unknown;
	readonly effects: readonly string[];
	readonly errors: readonly string[];
}

/** An in-process collector; `flush` writes it as one file of the collection directory. */
export class Collector {
	private readonly sets = new Map<keyof Omit<Coverage, "trials">, Set<string>>();
	private trials = 0;
	private readonly table = HOOK_EFFECTS();

	private add(field: keyof Omit<Coverage, "trials">, key: string): void {
		let s = this.sets.get(field);
		if (s === undefined) this.sets.set(field, (s = new Set()));
		s.add(key);
	}

	/** One handler evaluation (HookBus observer). */
	observation(o: ObservationLike): void {
		this.add("evaluated", `${o.rule} ${JSON.stringify(o.value ?? null)}`);
		for (const code of o.errors) this.add("ruleErrorCodes", code);
		const notAccepted = o.errors.includes("effect_not_accepted");
		for (const effect of o.effects.length > 0 ? o.effects : ["allow"]) {
			if (!accepts(o.hook, effect, this.table)) this.add("discarded", `${o.hook} ${effect}`);
			else if (!notAccepted || effect === "allow") this.add("applied", `${o.hook} ${effect}`);
		}
	}

	/** A finished forum trial: its trace kinds, rulebook in force, tool calls. */
	trial(outDir: string | null, toolCalls: Iterable<readonly { readonly tool: string; readonly is_error: boolean }[]> | null): void {
		this.trials++;
		if (outDir !== null) {
			const log = join(outDir, FORUM_LOG_FILE);
			if (existsSync(log))
				for (const line of readFileSync(log, "utf8").split("\n")) {
					if (line.trim() === "") continue;
					try {
						const kind = (JSON.parse(line) as { kind?: unknown }).kind;
						if (typeof kind === "string") this.add("kinds", kind);
					} catch {
						// a torn last line of a crashed trial
					}
				}
			const summary = join(outDir, SUMMARY_FILE);
			if (existsSync(summary)) {
				try {
					const rb = (JSON.parse(readFileSync(summary, "utf8")) as { rulebook?: unknown }).rulebook;
					for (const [key, value] of rulebookValues(rb)) this.add("inForce", `${key} ${JSON.stringify(value)}`);
				} catch {
					// no summary of the schema we read
				}
			}
		}
		for (const calls of toolCalls ?? [])
			for (const c of calls) {
				this.add("tools", c.tool);
				if (c.is_error) this.add("toolErrors", c.tool);
			}
	}

	snapshot(): Coverage {
		const c = emptyCoverage();
		for (const [field, s] of this.sets) (c[field] as string[]).push(...[...s].sort());
		c.trials = this.trials;
		return c;
	}

	flush(dir: string): void {
		if (this.trials === 0 && this.sets.size === 0) return;
		writeFileSync(join(dir, `coverage-${process.pid}-${Date.now()}.json`), JSON.stringify(this.snapshot()));
	}
}

/** `[key, value]` for every forum key and every thread type's keys (descriptions and auto_* options included). */
export function rulebookValues(rb: unknown): Array<[string, RuleValue]> {
	const out: Array<[string, RuleValue]> = [];
	if (typeof rb !== "object" || rb === null) return out;
	const r = rb as { forum?: { [k: string]: RuleValue }; thread_types?: { [t: string]: { [k: string]: RuleValue } } };
	for (const [k, v] of Object.entries(r.forum ?? {})) out.push([k, v]);
	for (const values of Object.values(r.thread_types ?? {}))
		for (const [k, v] of Object.entries(values)) if (k !== "description") out.push([k, v]);
	return out;
}

/** Observes a hook bus (anything with `observe(fn)`) into the collector; returns the removal, or null. */
export function observeBus(bus: unknown, collector: Collector): (() => void) | null {
	const b = bus as { observe?: (o: (x: ObservationLike) => void) => () => void } | null;
	if (b === null || typeof b !== "object" || typeof b.observe !== "function") return null;
	return b.observe((o) => collector.observation(o));
}

/** Merges every file of a collection directory. */
export function readCoverage(dir: string): Coverage {
	const merged = new Map<string, Set<string>>();
	let trials = 0;
	for (const f of readdirSync(dir).filter((x) => x.startsWith("coverage-") && x.endsWith(".json"))) {
		const c = JSON.parse(readFileSync(join(dir, f), "utf8")) as Coverage;
		trials += c.trials;
		for (const [field, list] of Object.entries(c)) {
			if (!Array.isArray(list)) continue;
			let s = merged.get(field);
			if (s === undefined) merged.set(field, (s = new Set()));
			for (const x of list) s.add(x);
		}
	}
	const c = emptyCoverage();
	for (const [field, s] of merged) (c as unknown as { [k: string]: string[] })[field] = [...s].sort();
	c.trials = trials;
	return c;
}

// ---------------------------------------------------------------------------------------------------------
// What the suite must cover (Q-M4-13)
// ---------------------------------------------------------------------------------------------------------

/** Kernel options (P1 03 section 7; kernel/src/options.ts declares them for the registry; the specs are repeated here). */
const KERNEL_OPTIONS: { readonly [key: string]: { readonly spec: ValueSpec; readonly default: RuleValue } } = {
	workspace: { spec: { kind: "enum", values: ["shared", "isolated"] }, default: "shared" },
	"team.spawn": { spec: { kind: "enum", values: ["on_assign", "upfront"] }, default: "on_assign" },
	"member.idle_turns": { spec: { kind: "int", min: 1, max: null }, default: 3 },
	"request.timeout_sec": { spec: { kind: "int", min: 30, max: null }, default: 600 },
	auto_open: { spec: { kind: "bool" }, default: false },
	auto_join: { spec: { kind: "bool" }, default: false },
};

/**
 * Tools whose documented errors must each have occurred (P1 04 sections 1.2 to 1.4). The collector sees that a tool
 * returned an error, not which one: the per-error checks are Q-M4-14's (stream C's tools tests); this asks that each
 * tool's error path ran at least once in the suite. `list_threads` and `list_tasks` take no input and document no error.
 * Nor does `wait` (04 section 1.2): an out-of-range `timeout_sec` is clamped to 10..1800, a malformed one is refused by
 * pi's schema check before the kernel sees the call (so there is no ToolCallRecord), and the kernel's wait never throws.
 */
export const TOOLS_WITH_ERRORS = [
	"post",
	"read_thread",
	"open_thread",
	"join_thread",
	"submit_plan",
	"amend_plan",
	"assign_task",
	"reopen_task",
	"close_thread",
	"decide",
	"merge_member",
	"claim_task",
	"close_task",
	"propose_task",
] as const;

export interface Requirements {
	applied: string[];
	discarded: string[];
	/** `<key> <JSON value>` that must have been in force in some trial. */
	inForce: string[];
	toolErrors: string[];
	kinds: string[];
	/** Hooks hook-status.md still lists as declared only (must be none). */
	declaredOnly: string[];
}

/** Every schema 2 event kind (test/trace.schema.json `$defs.event.oneOf`). */
export function schemaKinds(file = TRACE_SCHEMA_FILE): string[] {
	const defs = (JSON.parse(readFileSync(file, "utf8")) as { $defs: { [k: string]: { oneOf?: { $ref: string }[]; properties?: { kind?: { const?: string; enum?: string[] } } } } }).$defs;
	const kinds: string[] = [];
	for (const ref of defs.event?.oneOf ?? []) {
		const def = defs[ref.$ref.replace("#/$defs/", "")];
		const k = def?.properties?.kind;
		if (k?.const !== undefined) kinds.push(k.const);
		for (const e of k?.enum ?? []) kinds.push(e);
	}
	return [...new Set(kinds)].sort();
}

export function requirements(versionDir = BASE_VERSION): Requirements {
	const table = HOOK_EFFECTS();
	const applied: string[] = [];
	const discarded: string[] = [];
	for (const hook of HOOKS as readonly HookName[])
		for (const effect of EFFECTS as readonly EffectName[]) (accepts(hook, effect, table) ? applied : discarded).push(`${hook} ${effect}`);
	const inForce: string[] = [];
	const rulesDir = join(versionDir, "rules");
	for (const f of readdirSync(rulesDir).filter((x) => x.endsWith(".ts") && !x.endsWith(".test.ts")).sort()) {
		const rule = loadRuleFile(join(rulesDir, f));
		for (const v of valuesOf(rule)) inForce.push(`${rule.key} ${JSON.stringify(v)}`);
	}
	for (const [key, o] of Object.entries(KERNEL_OPTIONS)) for (const v of valuesOfSpec(o.spec, o.default)) inForce.push(`${key} ${JSON.stringify(v)}`);
	const status = existsSync(HOOK_STATUS_FILE) ? readFileSync(HOOK_STATUS_FILE, "utf8") : "";
	const declaredOnly = [...status.matchAll(/^\| H-\d+ \| `([a-z.]+)` \| ([^|]*)\|$/gm)].filter((m) => /declared/.test(m[2]!)).map((m) => m[1]!);
	return { applied, discarded, inForce: [...new Set(inForce)].sort(), toolErrors: [...TOOLS_WITH_ERRORS], kinds: schemaKinds(), declaredOnly };
}

export interface Missing {
	applied: string[];
	discarded: string[];
	inForce: string[];
	toolErrors: string[];
	kinds: string[];
	declaredOnly: string[];
}

export function missing(c: Coverage, r: Requirements): Missing {
	const lacking = (need: readonly string[], have: readonly string[]) => need.filter((x) => !have.includes(x));
	return {
		applied: lacking(r.applied, c.applied),
		discarded: lacking(r.discarded, c.discarded),
		inForce: lacking(r.inForce, c.inForce),
		toolErrors: lacking(r.toolErrors, c.toolErrors),
		kinds: lacking(r.kinds, c.kinds),
		declaredOnly: r.declaredOnly,
	};
}

export const gaps = (m: Missing): number => Object.values(m).reduce((n, l: string[]) => n + l.length, 0);

export function report(c: Coverage, r: Requirements): string {
	const m = missing(c, r);
	const line = (name: string, need: number, gap: readonly string[]) => `${name}: ${need - gap.length}/${need}${gap.length > 0 ? `\n  missing: ${gap.join(", ")}` : ""}`;
	return [
		`coverage over ${c.trials} forum trials`,
		line("(hook, effect) applied", r.applied.length, m.applied),
		line("(hook, effect) discarded", r.discarded.length, m.discarded),
		line("rule and option values in force", r.inForce.length, m.inForce),
		line("tools with an error", r.toolErrors.length, m.toolErrors),
		line("trace event kinds", r.kinds.length, m.kinds),
		`hooks still declared only in hook-status.md: ${m.declaredOnly.length === 0 ? "none" : m.declaredOnly.join(", ")}`,
	].join("\n");
}

// ---------------------------------------------------------------------------------------------------------
// Running the suite with collection on
// ---------------------------------------------------------------------------------------------------------

/** The suite's test files (package.json `test`), less the mutation and coverage tests. */
export function suiteFiles(): string[] {
	const tests = readdirSync(join(KERNEL_DIR, "test"))
		.filter((f) => f.endsWith(".test.ts") && !f.startsWith("mutation") && !f.startsWith("coverage."))
		.map((f) => join("test", f));
	const versions = join(DECORUM_DIR, "versions");
	const rules = readdirSync(versions, { withFileTypes: true })
		.filter((d) => d.isDirectory() && existsSync(join(versions, d.name, "rules")))
		.flatMap((d) => readdirSync(join(versions, d.name, "rules")).filter((f) => f.endsWith(".test.ts")).map((f) => join("..", "versions", d.name, "rules", f)));
	return [...tests.sort(), ...rules.sort()];
}

/** Runs the suite with collection into a fresh directory; returns it and the child's exit status. */
export function runSuiteWithCoverage(files = suiteFiles(), concurrency = 2): { dir: string; status: number | null; output: string } {
	const dir = mkdtempSync(join(tmpdir(), "decorum-coverage-"));
	const env: NodeJS.ProcessEnv = { ...process.env, [COVERAGE_DIR_ENV]: dir };
	delete env.NODE_TEST_CONTEXT;
	const r = spawnSync(
		process.execPath,
		["--import", "./test/isolate-git.ts", "--import", "./test/coverage-preload.ts", "--test", `--test-concurrency=${concurrency}`, "--test-reporter=dot", ...files],
		{ cwd: KERNEL_DIR, env, encoding: "utf8", maxBuffer: 256 * 1024 * 1024 },
	);
	return { dir, status: r.status, output: `${r.stdout}\n${r.stderr}` };
}

if (process.argv[1] !== undefined && fileURLToPath(import.meta.url) === process.argv[1]) {
	const args = process.argv.slice(2);
	let dir: string;
	if (args[0] === "--run") {
		const run = runSuiteWithCoverage();
		process.stdout.write(`suite exit ${run.status}; collection in ${run.dir}\n`);
		dir = run.dir;
	} else if (args[0] !== undefined) dir = args[0];
	else {
		process.stderr.write("usage: node test/coverage-report.ts --run | <collection dir>\n");
		process.exit(2);
	}
	const c = readCoverage(dir);
	const r = requirements();
	process.stdout.write(report(c, r) + "\n");
	process.exit(gaps(missing(c, r)) === 0 ? 0 : 1);
}
