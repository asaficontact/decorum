// The kernel's half of the check gate (P1 07 E-6, E-6a, E-8; W6.3): the steps of decorum/evolver/check.sh that need
// the kernel's own machinery (the rule sandbox's loader, the corpus, scripted trials, the trace schema). check.sh runs
// each as a separate process under the step's time limit and turns its findings into check-result records.
//
//   node src/main.ts gate rules --version-dir DIR
//       Step 4, the rule source checks: every rules/*.ts (not *.test.ts) is loaded through the rule sandbox's loader,
//       exactly as a trial loads it; a refusal is classified as file_name (declared key is not the file name, R-9),
//       import (a value import, R-10), export (the default export is not the last statement, R-10),
//       forbidden_identifier (R-10, R-16f; the identifier is named) or syntax (not strippable TypeScript, R-11, or a
//       reading the loader refuses, R-16f). Other problems of a declaration are left to step 6 (`rulebook check`).
//   node src/main.ts gate default-check --version-dir DIR --base-dir DIR --corpus FILE
//       Step 8 (R-3): for every rule whose key is not a rule of the base folder (v000-base), every handler is called,
//       under the rule's default value, on each corpus entry of its hook that the rule's scope reaches (R-8a), in the
//       sandbox; anything but allow (another effect, a throw, a timeout) is a `default_not_noop` finding naming the key
//       and the hook (the first such entry per hook).
//   node src/main.ts gate equivalence --version-dir DIR --parent-dir DIR --base-dir DIR
//       Step 9 (E-6a): run A, the gate's scripted scenarios (gate_scenarios.ts) against the parent folder; run B, the
//       same against a copy of the parent with this version's rules/ and the parent's rulebook, each added key at its
//       default and each removed key dropped. The normalised traces must hold the same events (`not_equivalent`, with
//       the scenario and the first differing event). A removed rule that is built in (a key of the base folder) or
//       whose value in the parent is not its default: `skip`, code `rule_removed`. For the root, check.sh passes the
//       copy of the root that lock_kernel.sh recorded as the parent.
//   node src/main.ts gate trace --out DIR
//       Step 10: reads a finished `--faux smoke` trial folder: summary.json must be schema 2 (else: this kernel's forum
//       mode is not Forum v2), every forum.jsonl event and the summary must validate against test/trace.schema.json,
//       the trial must have ended before the wall clock (`smoke_no_end`) with `valid` true, zero rule errors
//       (`rule_error`, one finding per rule error event, with the rule key and the error code) and zero notifications
//       dropped by the caps (`notifications_dropped`).
//
// Output: one JSON object on standard output, `{ "findings": [{ code, message, file, line, key }], ... }` (an empty
// list: the step passes), exit 0; a usage error exits 2. File paths in findings are relative to the version folder.
// The gate's trials run under $TMPDIR (check.sh points it at its own scratch folder).

import { chmodSync, cpSync, existsSync, lstatSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { basename, join, resolve } from "node:path";
import { parseArgs } from "node:util";
import type { HookName, RuleValue, Scope } from "./api.ts";
import type { GateScenario } from "./gate_scenarios.ts";
import { loadRule } from "./hooks.ts";
import type { RuleInfo } from "./registry.ts";
import { readYamlFile, RuleConfigError, rulebookViewFromData, rulebookYaml } from "./registry.ts";

export interface Finding {
	readonly code: string;
	readonly message: string;
	readonly file?: string | null;
	readonly line?: number | null;
	readonly key?: string | null;
}

const USAGE = `usage: main.ts gate rules --version-dir DIR
       main.ts gate default-check --version-dir DIR --base-dir DIR --corpus FILE
       main.ts gate equivalence --version-dir DIR --parent-dir DIR --base-dir DIR
       main.ts gate trace --out DIR`;

class GateUsageError extends Error {}

const require = createRequire(import.meta.url);

const ruleFiles = (versionDir: string): string[] => {
	const dir = join(versionDir, "rules");
	if (!existsSync(dir)) return [];
	return readdirSync(dir)
		.filter((n) => n.endsWith(".ts") && !n.endsWith(".test.ts"))
		.sort()
		.map((n) => join(dir, n));
};
const stem = (file: string) => basename(file).replace(/\.ts$/, "");
const canonical = (x: unknown): string => {
	if (Array.isArray(x)) return `[${x.map(canonical).join(",")}]`;
	if (typeof x === "object" && x !== null)
		return `{${Object.keys(x).sort().map((k) => `${JSON.stringify(k)}:${canonical((x as { [k: string]: unknown })[k])}`).join(",")}}`;
	return JSON.stringify(x === undefined ? null : x);
};

// ---------------------------------------------------------------------------------------------------------
// Step 4: rule source checks
// ---------------------------------------------------------------------------------------------------------

/**
 * The step 4 class of a loader refusal (sandbox.ts toDeclareScript, registry.ts validateDeclaration), or null for a
 * problem of the declaration itself (left to step 6).
 */
export function classifyLoadError(message: string): { readonly code: string; readonly what: string; readonly line: number | null } | null {
	const line = /(?:^|: )line (\d+):/.exec(message)?.[1];
	const at = line === undefined ? null : Number(line);
	if (/does not match the file name/.test(message)) return { code: "file_name", what: "the declared key does not match the file name (R-9)", line: at };
	if (/dynamic import\(\)/.test(message)) return { code: "forbidden_identifier", what: "forbidden identifier 'import()' (R-10)", line: at };
	if (/import\.meta is not allowed/.test(message)) return { code: "forbidden_identifier", what: "forbidden identifier 'import.meta' (R-10)", line: at };
	if (/only `import type` is allowed/.test(message)) return { code: "import", what: "a value import; only `import type` is allowed (R-10)", line: at };
	const ident = /`([^`]+)` is not allowed in a rule file/.exec(message)?.[1];
	if (ident !== undefined) return { code: "forbidden_identifier", what: `forbidden identifier '${ident}' (${/R-16f/.test(message) ? "R-16f" : "R-10"})`, line: at };
	if (/default export must be the file's last statement|a rule file has one export/.test(message))
		return { code: "export", what: "the default export must be the last statement, `export default <name>;` (R-10)", line: at };
	if (/\(R-11\)|syntax error|\(R-16f\)/.test(message)) return { code: "syntax", what: "syntax a rule file may not use (R-11, R-16f)", line: at };
	return null;
}

export function ruleSourceFindings(versionDir: string): Finding[] {
	const findings: Finding[] = [];
	for (const file of ruleFiles(versionDir)) {
		try {
			loadRule(file);
		} catch (e) {
			if (!(e instanceof RuleConfigError)) throw e;
			const detail = e.message.startsWith(`${file}: `) ? e.message.slice(file.length + 2) : e.message;
			const c = classifyLoadError(detail);
			if (c === null) continue;
			const rel = `rules/${basename(file)}`;
			findings.push({ code: c.code, message: `${rel}: ${c.what}: ${detail}`, file: rel, line: c.line, key: stem(file) });
		}
	}
	return findings;
}

// ---------------------------------------------------------------------------------------------------------
// Step 8: default check over the corpus
// ---------------------------------------------------------------------------------------------------------

interface CorpusLine {
	readonly scenario?: string;
	readonly hook: HookName;
	readonly event: { readonly hook: HookName; readonly thread?: unknown; readonly [k: string]: unknown };
	readonly state: unknown;
}

/** R-8a and R-7: does a rule of this scope get called for this event at all? */
function reaches(scope: readonly Scope[], event: CorpusLine["event"]): boolean {
	if (scope.includes("forum")) return true;
	if (["trial.start", "trial.end", "plan.submit", "plan.amend", "clock.tick"].includes(event.hook)) return false;
	if (event.hook === "thread.create") return true;
	return event.thread !== null && event.thread !== undefined;
}

export function defaultCheckFindings(versionDir: string, baseDir: string, corpusFile: string): { readonly findings: Finding[]; readonly checked: { [key: string]: number } } {
	if (!existsSync(corpusFile)) return { findings: [{ code: "corpus_missing", message: `the corpus ${corpusFile} does not exist (lock_kernel.sh records it, E-8)` }], checked: {} };
	const corpus = readFileSync(corpusFile, "utf8")
		.split("\n")
		.filter((l) => l.trim() !== "")
		.map((l) => JSON.parse(l) as CorpusLine);
	const texts = corpus.map((c) => ({ event: JSON.stringify(c.event), state: JSON.stringify(c.state) }));
	const builtIn = new Set(ruleFiles(baseDir).map(stem));
	const findings: Finding[] = [];
	const checked: { [key: string]: number } = {};
	for (const file of ruleFiles(versionDir)) {
		const rule = loadRule(file);
		const { key, hooks, scope } = rule.info;
		if (builtIn.has(key)) continue;
		const value = JSON.stringify(rule.info.default);
		checked[key] = 0;
		for (const hook of hooks) {
			for (const [i, c] of corpus.entries()) {
				if (c.hook !== hook || !reaches(scope, c.event)) continue;
				checked[key]++;
				const r = rule.call(hook, texts[i]!.event, texts[i]!.state, value);
				const acted = r.effects.filter((e) => e.effect !== "allow").map((e) => e.effect);
				if (acted.length === 0 && r.errors.length === 0) continue;
				const what = r.errors.length > 0 ? `${r.errors[0]!.code}: ${r.errors[0]!.message}` : `returned ${acted.join(", ")}`;
				findings.push({
					code: "default_not_noop",
					message: `rules/${basename(file)}: ${key} under its default ${value} is not a no-op at ${hook}: ${what} (corpus entry ${i + 1}${c.scenario ? `, scenario ${c.scenario}` : ""}; R-3)`,
					file: `rules/${basename(file)}`,
					key,
				});
				break;
			}
		}
	}
	return { findings, checked };
}

// ---------------------------------------------------------------------------------------------------------
// Step 9: base equivalence
// ---------------------------------------------------------------------------------------------------------

/** The owner's write permission on every folder and file under `dir` (a copy of a read-only folder keeps its modes). */
function makeWritable(dir: string): void {
	const st = lstatSync(dir);
	if (st.isSymbolicLink()) return;
	chmodSync(dir, (st.mode & 0o7777) | (st.isDirectory() ? 0o700 : 0o600));
	if (st.isDirectory()) for (const n of readdirSync(dir)) makeWritable(join(dir, n));
}

export interface EquivalenceResult {
	readonly status: "pass" | "fail" | "skip";
	readonly findings: Finding[];
	readonly code?: string;
	readonly message: string;
	readonly scenarios: readonly string[];
}

function rulesByKey(dir: string): Map<string, RuleInfo> {
	return new Map(ruleFiles(dir).map((f) => [stem(f), loadRule(f).info]));
}

/** Folder B (E-6a): the parent with this version's rules/, the parent's rulebook, added keys at their defaults, removed keys dropped. */
export function equivalenceFolderB(parentDir: string, versionDir: string, dest: string, added: readonly RuleInfo[], removed: readonly string[]): string {
	cpSync(parentDir, dest, { recursive: true });
	makeWritable(dest);
	rmSync(join(dest, "rules"), { recursive: true, force: true });
	cpSync(join(versionDir, "rules"), join(dest, "rules"), { recursive: true });
	makeWritable(join(dest, "rules"));
	const file = join(dest, "rulebook.yaml");
	const view = rulebookViewFromData(readYamlFile(file), file);
	const forum: { [k: string]: RuleValue } = { ...view.forum };
	const types: { [t: string]: { [k: string]: RuleValue } } = {};
	for (const [t, values] of Object.entries(view.thread_types)) types[t] = { ...values } as { [k: string]: RuleValue };
	for (const a of added) {
		if (a.scope.includes("forum")) forum[a.key] = a.default;
		else for (const t of Object.keys(types)) types[t]![a.key] = a.default;
	}
	for (const k of removed) {
		delete forum[k];
		for (const t of Object.keys(types)) delete types[t]![k];
	}
	writeFileSync(file, rulebookYaml({ ...view, forum, thread_types: types } as never));
	return dest;
}

export async function equivalence(versionDir: string, parentDir: string, baseDir: string, only?: readonly GateScenario[]): Promise<EquivalenceResult> {
	// The scenarios (and through them pi and the trial) load only here: the other gate commands need no trial.
	const { EQUIVALENCE_SCENARIOS, firstDifference, normaliseTrace, runGateScenario } = await import("./gate_scenarios.ts");
	const scenarios = only ?? EQUIVALENCE_SCENARIOS;
	const mine = rulesByKey(versionDir);
	const theirs = rulesByKey(parentDir);
	const builtIn = new Set(ruleFiles(baseDir).map(stem));
	const added = [...mine.values()].filter((r) => !theirs.has(r.key));
	const removed = [...theirs.keys()].filter((k) => !mine.has(k));
	const names = scenarios.map((s) => s.name);
	if (removed.length > 0) {
		const file = join(parentDir, "rulebook.yaml");
		const view = rulebookViewFromData(readYamlFile(file), file);
		for (const k of removed) {
			const info = theirs.get(k)!;
			const values = [view.forum[k], ...Object.values(view.thread_types).map((v) => (v as { [x: string]: unknown })[k])].filter((v) => v !== undefined);
			const notNoop = builtIn.has(k) ? `${k} is a built-in rule (a rule of v000-base)` : values.some((v) => canonical(v) !== canonical(info.default)) ? `${k} is set in the parent to a value other than its default` : null;
			if (notNoop !== null)
				return { status: "skip", findings: [], code: "rule_removed", message: `not run: the version removes ${notNoop}, so its parent's behaviour is not a no-op to compare with (E-6a); evaluation decides`, scenarios: names };
		}
	}
	const scratch = mkdtempSync(join(tmpdir(), "decorum-equivalence-"));
	try {
		const folderB = equivalenceFolderB(parentDir, versionDir, join(scratch, basename(versionDir)), added, removed);
		const dropKeys = added.map((a) => a.key);
		const unpath = (s: string) => s.split(folderB).join("<version>").split(parentDir).join("<version>");
		let ran = 0;
		for (const s of scenarios) {
			const a = await runGateScenario(s, parentDir);
			const b = await runGateScenario(s, folderB);
			for (const [run, which] of [[a, "A"], [b, "B"]] as const)
				if (run.error !== null && !run.configError) {
					const message = `scenario ${s.name}: run ${which} crashed before writing a trace: ${unpath(run.error)} (the gate's scenarios are forum v2 trials: a kernel before M4 stream C cannot run them)`;
					return { status: "fail", findings: [{ code: "scenario_failed", message }], message, scenarios: names };
				}
			if (a.error !== null || b.error !== null) {
				// The same configuration refusal in both runs (a `--set` entry the version does not have) is equal behaviour.
				if (a.error !== null && b.error !== null && unpath(a.error) === unpath(b.error)) continue;
				const message = `scenario ${s.name}: ${a.error !== null ? `run A did not start (${unpath(a.error)})` : "run A ran"} but ${b.error !== null ? `run B did not start (${unpath(b.error)})` : "run B ran"}`;
				return { status: "fail", findings: [{ code: "not_equivalent", message }], message, scenarios: names };
			}
			if (a.summary !== null && (JSON.parse(a.summary) as { schema_version?: unknown }).schema_version !== 2) {
				const message = `scenario ${s.name}: the trial's summary.json is not trace schema 2: this kernel's forum mode is not Forum v2 yet (M4 stream C), so the gate's scenarios cannot run`;
				return { status: "fail", findings: [{ code: "forum_not_v2", message }], message, scenarios: names };
			}
			ran++;
			const ta = normaliseTrace(a.trace, { roots: a.roots });
			const tb = normaliseTrace(b.trace, { roots: b.roots, dropKeys });
			const d = firstDifference(ta, tb);
			if (d !== null) {
				const kind = (JSON.parse(d.event) as { kind?: string }).kind ?? "?";
				const message = `scenario ${s.name}: the traces differ; first differing event (${kind}, event ${d.index + 1} of run ${d.side}, only in run ${d.side === "A" ? "A, the parent" : "B, this version's rules"}): ${d.event.slice(0, 600)}`;
				return { status: "fail", findings: [{ code: "not_equivalent", message, key: d.event.match(/"rule":"([^"]+)"/)?.[1] ?? null }], message, scenarios: names };
			}
		}
		if (ran === 0) {
			const message = `no scenario could run against the parent (every one was refused as configured): nothing was compared`;
			return { status: "fail", findings: [{ code: "scenario_failed", message }], message, scenarios: names };
		}
		return { status: "pass", findings: [], message: `${ran} of ${scenarios.length} scenarios ran, equal traces${added.length ? `; added at their defaults: ${dropKeys.join(", ")}` : ""}${removed.length ? `; removed: ${removed.join(", ")}` : ""}`, scenarios: names };
	} finally {
		rmSync(scratch, { recursive: true, force: true });
	}
}

// ---------------------------------------------------------------------------------------------------------
// Step 10: the smoke trial's folder
// ---------------------------------------------------------------------------------------------------------

interface AjvError {
	instancePath: string;
	message?: string;
	keyword: string;
}
interface Validate {
	(data: unknown): boolean;
	errors?: AjvError[] | null;
}

function traceValidators(): { event: Validate; summary: Validate } {
	const schemaFile = join(import.meta.dirname, "..", "test", "trace.schema.json");
	const schema = JSON.parse(readFileSync(schemaFile, "utf8")) as { $id: string };
	const Ajv2020 = require("ajv/dist/2020.js") as { default: new (opts: object) => { addSchema(s: object): { getSchema(ref: string): Validate | undefined } } };
	const ajv = new Ajv2020.default({ strict: false, allErrors: true }).addSchema(schema);
	return { event: ajv.getSchema(`${schema.$id}#/$defs/event`)!, summary: ajv.getSchema(`${schema.$id}#/$defs/summary`)! };
}

const ajvText = (v: Validate): string => (v.errors ?? []).slice(0, 3).map((e) => `${e.instancePath || "(root)"} ${e.keyword}: ${e.message ?? ""}`).join("; ");

export function smokeTraceFindings(outDir: string): Finding[] {
	const summaryFile = join(outDir, "summary.json");
	if (!existsSync(summaryFile)) return [{ code: "smoke_no_summary", message: "the smoke trial wrote no summary.json (see its runtime.log)" }];
	const summary = JSON.parse(readFileSync(summaryFile, "utf8")) as { [k: string]: unknown };
	if (summary.schema_version !== 2)
		return [
			{
				code: "forum_not_v2",
				message: `the smoke trial's summary.json is not trace schema 2 (schema_version ${JSON.stringify(summary.schema_version ?? null)}): this kernel's forum mode is not Forum v2 yet (M4 stream C), so the scripted smoke trial cannot be judged`,
			},
		];
	const v = traceValidators();
	const findings: Finding[] = [];
	if (!v.summary(summary)) findings.push({ code: "trace_invalid", message: `summary.json does not validate against trace.schema.json: ${ajvText(v.summary)}` });
	const lines = existsSync(join(outDir, "forum.jsonl")) ? readFileSync(join(outDir, "forum.jsonl"), "utf8").split("\n").filter((l) => l.trim() !== "") : [];
	if (lines.length === 0) findings.push({ code: "trace_invalid", message: "the smoke trial wrote no forum.jsonl events" });
	const events: Array<{ [k: string]: unknown }> = [];
	let invalid = 0;
	for (const [i, line] of lines.entries()) {
		let ev: { [k: string]: unknown };
		try {
			ev = JSON.parse(line);
		} catch {
			findings.push({ code: "trace_invalid", message: `forum.jsonl line ${i + 1} is not JSON` });
			continue;
		}
		events.push(ev);
		if (!v.event(ev) && invalid++ < 5) findings.push({ code: "trace_invalid", message: `forum.jsonl line ${i + 1} (${String(ev.kind)}) does not validate against trace.schema.json: ${ajvText(v.event)}` });
	}
	if (summary.end_reason === "limits.wall_clock_sec")
		findings.push({ code: "smoke_no_end", message: "the smoke trial was still running at the wall clock (end_reason limits.wall_clock_sec): a rule kept it from ending" });
	for (const ev of events.filter((e) => e.kind === "rule_error"))
		findings.push({
			code: "rule_error",
			message: `rule ${String(ev.rule)} raised a rule error at ${String(ev.hook)} during the smoke trial (code ${String(ev.code)}): ${String(ev.message ?? "")}`,
			key: typeof ev.rule === "string" ? ev.rule : null,
			file: typeof ev.rule === "string" ? `rules/${ev.rule}.ts` : null,
		});
	if (typeof summary.rule_errors === "number" && summary.rule_errors > 0 && !events.some((e) => e.kind === "rule_error"))
		findings.push({ code: "rule_error", message: `summary.json counts ${summary.rule_errors} rule errors` });
	if (typeof summary.notifications_dropped === "number" && summary.notifications_dropped > 0) {
		const by = [...new Set(events.filter((e) => e.kind === "notification" && e.dropped === true).map((e) => String(e.rule)))];
		findings.push({ code: "notifications_dropped", message: `${summary.notifications_dropped} notifications were dropped by the caps during the smoke trial${by.length ? ` (rules ${by.join(", ")})` : ""}`, key: by[0] ?? null });
	}
	if (summary.valid !== true && !findings.some((f) => f.code === "rule_error"))
		findings.push({ code: "smoke_invalid", message: `the smoke trial is not valid (validity ${String(summary.validity)}, infra_reason ${String(summary.infra_reason)}, end_reason ${String(summary.end_reason)})` });
	return findings;
}

// ---------------------------------------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------------------------------------

function dirOf(values: { [k: string]: unknown }, name: string): string {
	const v = values[name];
	if (typeof v !== "string" || v === "") throw new GateUsageError(`--${name} is required.\n${USAGE}`);
	return resolve(v);
}

export async function gateMain(argv: string[]): Promise<number> {
	const [sub, ...rest] = argv;
	try {
		const { values } = parseArgs({
			args: rest,
			options: { "version-dir": { type: "string" }, "base-dir": { type: "string" }, "parent-dir": { type: "string" }, corpus: { type: "string" }, out: { type: "string" } },
			strict: true,
		});
		let result: object;
		if (sub === "rules") result = { findings: ruleSourceFindings(dirOf(values, "version-dir")) };
		else if (sub === "default-check") result = defaultCheckFindings(dirOf(values, "version-dir"), dirOf(values, "base-dir"), dirOf(values, "corpus"));
		else if (sub === "equivalence") result = await equivalence(dirOf(values, "version-dir"), dirOf(values, "parent-dir"), dirOf(values, "base-dir"));
		else if (sub === "trace") result = { findings: smokeTraceFindings(dirOf(values, "out")) };
		else throw new GateUsageError(`gate: the subcommands are rules, default-check, equivalence and trace.\n${USAGE}`);
		process.stdout.write(JSON.stringify(result) + "\n");
		return 0;
	} catch (e) {
		if (e instanceof GateUsageError || (e as { code?: string }).code?.startsWith("ERR_PARSE_ARGS")) {
			process.stderr.write(`gate: ${(e as Error).message}\n`);
			return 2;
		}
		throw e;
	}
}
