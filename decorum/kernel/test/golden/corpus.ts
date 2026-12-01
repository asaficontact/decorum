// The event-and-state corpus (P1 07 E-8; W6.2; Q-M6-3): pairs of a hook event and the state view a rule received with
// it, recorded from the hook bus (HookBus.observe) while the gate's scripted scenarios (src/gate_scenarios.ts) run
// against v000-base. Gate step 8 (`main.ts gate default-check`) calls every handler of a rule a version adds, under the
// rule's default value, on each matching entry, and requires allow and no other effect (R-3).
//
//   cd decorum/kernel
//   node test/golden/corpus.ts record [--out FILE] [--version-dir DIR] [--keep-valid]   # writes test/golden/corpus.jsonl
//   node test/golden/corpus.ts check [FILE]                              # Q-M6-3 on a corpus file; exit 1 on a problem
//
// lock_kernel.sh runs `record --keep-valid` when it regenerates the goldens (E-7). Recording needs forum v2 (M4 stream
// C): every scenario is a scripted forum trial. A recording is a sample taken on a real clock (times, and which raises
// the even spacing keeps, vary from run to run), so two recordings of the same kernel are never the same bytes. With
// `--keep-valid` the recorder still records (so a recorder broken by a kernel change is caught), but leaves the existing
// file untouched when it still meets E-8 against the current API types (corpusProblems) and holds every gate scenario
// with no trace of the observer rule (`keptProblems`); otherwise it writes the new recording. Without the flag every
// lock would leave a changed corpus behind and refuse (lock_kernel.sh step 4).
//
// How every hook is seen: observers are told of handler calls only, so the recorder runs a copy of the version folder
// with one extra rule, `corpus.observe`, which handles all 20 hooks with no effect. Each raise (and probe) then gives
// exactly one observation of that rule: its event and the state JSON the bus serialised for that raise. The extra
// rule's traces in the state (`rulebook.forum`, `effects`) are removed before writing. The trials run on a clock 1000
// times faster than the real one, so `clock.tick` (every 30 s of trial time) fires.
//
// Format: one JSON object per line, `{ "scenario", "hook", "probe", "event", "state" }`, where `event` is a
// HookEvents[hook] and `state` a StateData (src/state.ts: the data behind a StateView, as the sandbox receives it).
// Entries are grouped by hook in the order of api.ts HOOKS; within a hook they keep recording order. At most
// MAX_PER_HOOK entries are kept per hook (evenly spaced over the recording, so every scenario contributes); hooks
// that fire once per trial keep every occurrence.

import { cpSync, existsSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { HookName } from "../../src/api.ts";
import { HOOKS } from "../../src/api.ts";
import { fastScheduler, GATE_SCENARIOS, runGateScenario, type GateScenario } from "../../src/gate_scenarios.ts";
import type { HookObservation, HookObserver } from "../../src/hooks.ts";
import { readYamlFile, rulebookViewFromData, rulebookYaml } from "../../src/registry.ts";
import type { StateData } from "../../src/state.ts";
import { stateViewFromData } from "../../src/state.ts";
import { makeEvent, makeState } from "../../src/testing.ts";

export const CORPUS_FILE = join(import.meta.dirname, "corpus.jsonl");
export const BASE_VERSION = join(import.meta.dirname, "..", "..", "..", "versions", "v000-base");
/** The observer rule's key (never a key of a real version: the gate refuses no key, but v000-base has none like it). */
export const OBSERVER_KEY = "corpus.observe";
/** Hooks that fire once per trial (E-8): every occurrence is kept. */
export const ONCE_HOOKS: readonly HookName[] = ["trial.start", "trial.end", "plan.submit"];
/** E-8, Q-M6-3: at least this many pairs for each other hook. */
export const MIN_PER_HOOK = 20;
/** Kept per hook, to keep the file small (each state is a few kilobytes). */
export const MAX_PER_HOOK = 25;
/** The recording clock's speed-up (clock.tick every 30 s of trial time = every 30 ms). */
export const CLOCK_FACTOR = 1000;

export interface CorpusEntry {
	readonly scenario: string;
	readonly hook: HookName;
	readonly probe: boolean;
	readonly event: { readonly hook: HookName; readonly [field: string]: unknown };
	readonly state: StateData;
}

// ---------------------------------------------------------------------------------------------------------
// The observer rule and the observed version folder
// ---------------------------------------------------------------------------------------------------------

/** The source of `corpus.observe`: a handler for every hook, each returning allow. */
export function observerRuleSource(): string {
	const handlers = HOOKS.map((h) => `    ${JSON.stringify(h)}: () => allow(),`).join("\n");
	return `// The corpus recorder's observer rule (test/golden/corpus.ts): handles every hook, never acts.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow }) => ({
  key: ${JSON.stringify(OBSERVER_KEY)},
  scope: ["forum", "thread_type"],
  enforcement: "detected",
  value: { kind: "bool" },
  default: false,
  describe: {
    true: "Corpus recording: every event is observed.",
    false: "Corpus recording: off.",
  },
  on: {
${handlers}
  },
});
export default rule;
`;
}

/** A copy of `versionDir` under `scratch` with the observer rule added and set to true. Returns the copy's path. */
export function observedVersion(versionDir: string, scratch: string): string {
	const dir = join(scratch, "observed");
	cpSync(versionDir, dir, { recursive: true });
	writeFileSync(join(dir, "rules", `${OBSERVER_KEY}.ts`), observerRuleSource());
	const file = join(dir, "rulebook.yaml");
	const view = rulebookViewFromData(readYamlFile(file), file);
	writeFileSync(file, rulebookYaml({ ...view, forum: { ...view.forum, [OBSERVER_KEY]: true } }));
	return dir;
}

// ---------------------------------------------------------------------------------------------------------
// Recording
// ---------------------------------------------------------------------------------------------------------

/** The observer rule's traces taken out of a state (its rulebook value and its effect records). */
function withoutObserver(state: StateData): StateData {
	const forum = { ...state.rulebook.forum };
	delete forum[OBSERVER_KEY];
	const thread_types: { [t: string]: { [k: string]: unknown } } = {};
	for (const [t, values] of Object.entries(state.rulebook.thread_types)) {
		const v = { ...values } as { [k: string]: unknown };
		delete v[OBSERVER_KEY];
		thread_types[t] = v;
	}
	const effects = { ...state.effects };
	delete effects[OBSERVER_KEY];
	return { ...state, rulebook: { ...state.rulebook, forum, thread_types } as StateData["rulebook"], effects };
}

/** Collects one entry per observation of the observer rule. */
export class CorpusRecorder {
	readonly entries: CorpusEntry[] = [];
	/** An observer for one scenario's trial. */
	observer(scenario: string): HookObserver {
		return (o: HookObservation) => {
			if (o.rule !== OBSERVER_KEY) return;
			const state = withoutObserver(JSON.parse(o.stateJson) as StateData);
			this.entries.push({ scenario, hook: o.hook, probe: o.probe, event: structuredClone(o.event) as unknown as CorpusEntry["event"], state });
		};
	}
}

/** At most `max` entries per hook (evenly spaced), every entry of a once-per-trial hook; grouped in HOOKS order. */
export function selectEntries(entries: readonly CorpusEntry[], max = MAX_PER_HOOK): CorpusEntry[] {
	const out: CorpusEntry[] = [];
	for (const hook of HOOKS) {
		const all = entries.filter((e) => e.hook === hook);
		if (ONCE_HOOKS.includes(hook) || all.length <= max) {
			out.push(...all);
			continue;
		}
		for (let k = 0; k < max; k++) out.push(all[Math.floor((k * all.length) / max)]!);
	}
	return out;
}

export interface RecordOptions {
	readonly versionDir?: string;
	readonly scenarios?: readonly GateScenario[];
	readonly log?: (line: string) => void;
}

/** Runs every scenario against an observed copy of the version folder and returns the selected entries. */
export async function recordCorpus(o: RecordOptions = {}): Promise<CorpusEntry[]> {
	const scratch = mkdtempSync(join(tmpdir(), "decorum-corpus-"));
	try {
		const dir = observedVersion(resolve(o.versionDir ?? BASE_VERSION), scratch);
		const recorder = new CorpusRecorder();
		for (const s of o.scenarios ?? GATE_SCENARIOS) {
			const before = recorder.entries.length;
			const run = await runGateScenario(s, dir, { observe: recorder.observer(s.name), scheduler: fastScheduler(CLOCK_FACTOR), wallClockSec: 3600 });
			if (run.error !== null) throw new Error(`scenario ${s.name} did not run: ${run.error}`);
			o.log?.(`${s.name}: ${recorder.entries.length - before} pairs`);
		}
		return selectEntries(recorder.entries);
	} finally {
		rmSync(scratch, { recursive: true, force: true });
	}
}

export function writeCorpus(file: string, entries: readonly CorpusEntry[]): void {
	const tmp = `${file}.${process.pid}.tmp`;
	writeFileSync(tmp, entries.map((e) => JSON.stringify(e)).join("\n") + "\n");
	renameSync(tmp, file);
}

export function readCorpus(file: string = CORPUS_FILE): CorpusEntry[] {
	return readFileSync(file, "utf8")
		.split("\n")
		.filter((l) => l.trim() !== "")
		.map((l) => JSON.parse(l) as CorpusEntry);
}

// ---------------------------------------------------------------------------------------------------------
// Q-M6-3: what a corpus must hold
// ---------------------------------------------------------------------------------------------------------

const typeOf = (x: unknown): string => (x === null ? "null" : Array.isArray(x) ? "array" : typeof x);

/**
 * Problems of an event against the API types (api.ts HookEvents): every field of the hook's event (testing.ts
 * makeEvent gives one with each field at its default) is present, with the default's JSON type where the default is not
 * null; `actor` is an Actor; `thread` a ThreadRef or null.
 */
export function eventProblems(e: CorpusEntry["event"], hook: HookName): string[] {
	const out: string[] = [];
	if (e.hook !== hook) out.push(`event.hook is ${JSON.stringify(e.hook)}, not ${hook}`);
	const template = makeEvent(hook) as unknown as { [k: string]: unknown };
	for (const [k, v] of Object.entries(template)) {
		if (!(k in e)) out.push(`${hook}: event has no ${k}`);
		else if (v !== null && e[k] !== null && typeOf(e[k]) !== typeOf(v) && !(k === "approved")) out.push(`${hook}: event.${k} is ${typeOf(e[k])}, not ${typeOf(v)}`);
	}
	const actor = e.actor as { name?: unknown; role?: unknown } | null;
	if (typeof actor?.name !== "string" || !["manager", "member", "kernel"].includes(String(actor?.role))) out.push(`${hook}: event.actor is not an Actor`);
	const thread = e.thread as { id?: unknown; type?: unknown } | null;
	if (thread !== null && (typeof thread?.id !== "string" || typeof thread?.type !== "string")) out.push(`${hook}: event.thread is not a ThreadRef or null`);
	if (typeof e.seq !== "number" || typeof e.at !== "string" || Number.isNaN(Date.parse(e.at))) out.push(`${hook}: event.seq or event.at is malformed`);
	return out;
}

/** Problems of a state against StateData (state.ts): the same fields as an empty trial's, each of the same JSON type. */
export function stateProblems(s: StateData, where: string): string[] {
	const out: string[] = [];
	const template = makeState() as unknown as { [k: string]: unknown };
	const data = s as unknown as { [k: string]: unknown };
	const fields = ["clock", "manager", "limits", "plan", "members", "threads", "usage", "requests", "decisions", "rulebook", "posts", "tool_calls", "effects"];
	for (const k of fields) if (!(k in data)) out.push(`${where}: state has no ${k}`);
	for (const k of Object.keys(data)) if (!fields.includes(k)) out.push(`${where}: state has an unknown field ${k}`);
	for (const k of fields.filter((f) => f in template && typeof template[f] !== "function"))
		if (k in data && typeOf(data[k]) !== typeOf(template[k])) out.push(`${where}: state.${k} is ${typeOf(data[k])}, not ${typeOf(template[k])}`);
	try {
		const view = stateViewFromData(s, Date.parse);
		for (const id of Object.keys(view.threads)) view.posts(id);
		view.toolCalls(view.manager);
	} catch (e) {
		out.push(`${where}: state does not make a StateView: ${e instanceof Error ? e.message : String(e)}`);
	}
	return out;
}

/** Q-M6-3: every hook appears; at least MIN_PER_HOOK pairs for each hook that fires more than once per trial; valid pairs. */
export function corpusProblems(entries: readonly CorpusEntry[]): string[] {
	const out: string[] = [];
	for (const hook of HOOKS) {
		const n = entries.filter((e) => e.hook === hook).length;
		if (n === 0) out.push(`no pair for ${hook}`);
		else if (!ONCE_HOOKS.includes(hook) && n < MIN_PER_HOOK) out.push(`${hook}: ${n} pairs, fewer than ${MIN_PER_HOOK}`);
	}
	for (const [i, e] of entries.entries()) {
		if (!(HOOKS as readonly string[]).includes(e.hook)) {
			out.push(`entry ${i + 1}: unknown hook ${JSON.stringify(e.hook)}`);
			continue;
		}
		out.push(...eventProblems(e.event, e.hook).map((p) => `entry ${i + 1}: ${p}`));
		out.push(...stateProblems(e.state, `entry ${i + 1} (${e.hook})`));
	}
	return out;
}

/** Why an existing corpus file may not be kept by `record --keep-valid` (empty: it may). */
export function keptProblems(file: string): string[] {
	if (!existsSync(file)) return [`${file} does not exist`];
	let entries: CorpusEntry[];
	try {
		entries = readCorpus(file);
	} catch (e) {
		return [`${file} does not parse: ${e instanceof Error ? e.message : String(e)}`];
	}
	const out = corpusProblems(entries);
	for (const s of GATE_SCENARIOS) if (!entries.some((e) => e.scenario === s.name)) out.push(`no pair from scenario ${s.name}`);
	for (const e of entries) if (!GATE_SCENARIOS.some((s) => s.name === e.scenario)) out.push(`pair from unknown scenario ${JSON.stringify(e.scenario)}`);
	if (readFileSync(file, "utf8").includes(OBSERVER_KEY)) out.push(`the observer rule ${OBSERVER_KEY} left a trace`);
	return [...new Set(out)];
}

// ---------------------------------------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------------------------------------

async function main(argv: string[]): Promise<number> {
	const [cmd, ...rest] = argv;
	const flag = (name: string): string | undefined => {
		const i = rest.indexOf(name);
		return i >= 0 ? rest[i + 1] : undefined;
	};
	if (cmd === "record") {
		const out = resolve(flag("--out") ?? CORPUS_FILE);
		const t0 = Date.now();
		const entries = await recordCorpus({ versionDir: flag("--version-dir"), log: (l) => process.stderr.write(`corpus: ${l}\n`) });
		const problems = corpusProblems(entries);
		if (problems.length > 0) {
			process.stderr.write(`corpus: the recording does not meet E-8 / Q-M6-3; nothing written:\n${problems.slice(0, 40).map((p) => `  ${p}`).join("\n")}\n`);
			return 1;
		}
		if (rest.includes("--keep-valid")) {
			const stale = keptProblems(out);
			if (stale.length === 0) {
				process.stdout.write(`kept ${out}: it still meets E-8 against the current API types (the new recording, ${entries.length} pairs, is not written)\n`);
				return 0;
			}
			process.stdout.write(`${out} is not kept (${stale.length} problem(s)); first: ${stale[0]}\n`);
		}
		writeCorpus(out, entries);
		process.stdout.write(`wrote ${out}: ${entries.length} pairs (${Date.now() - t0} ms)\n`);
		return 0;
	}
	if (cmd === "check") {
		const file = resolve(rest[0] ?? CORPUS_FILE);
		if (!existsSync(file)) {
			process.stderr.write(`corpus: ${file} does not exist\n`);
			return 1;
		}
		const problems = corpusProblems(readCorpus(file));
		for (const p of problems.slice(0, 100)) process.stderr.write(`corpus: ${p}\n`);
		if (problems.length === 0) process.stdout.write(`${file}: ok\n`);
		return problems.length === 0 ? 0 : 1;
	}
	process.stderr.write("usage: node test/golden/corpus.ts record [--out FILE] [--version-dir DIR] [--keep-valid] | check [FILE]\n");
	return 2;
}

if (process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	main(process.argv.slice(2)).then(
		(code) => process.exit(code),
		(e: unknown) => {
			process.stderr.write(`corpus: ${e instanceof Error ? (e.stack ?? e.message) : String(e)}\n`);
			process.exit(1);
		},
	);
}
