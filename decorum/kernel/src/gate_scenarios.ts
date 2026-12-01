// The gate's scripted scenarios (P1 07 E-6a and E-8; W6.2, W6.3): forum trials with scripted agents on pi's faux
// provider, run against a version folder. Two users:
//
// - gate step 9, base equivalence (gate.ts `gate equivalence`): every scenario runs against folder A and folder B and
//   their normalised traces are compared (normaliseTrace);
// - the event-and-state corpus of gate step 8 (test/golden/corpus.ts, E-8): every scenario runs against v000-base
//   with an observer on the hook bus, on a fast clock so that `clock.tick` fires.
//
// The scripts are `--faux smoke` and `--faux deadlock` (faux.ts) and `busy` below, each under several rulebook values
// (`--set`), so that every hook fires and the states vary: refusals, deferrals and requests, notifications, idle
// members, plan amendments, proposals, claims, isolated workspaces. A scenario need not finish its tasks: a value may
// legitimately refuse what its script does; each script ends under every value (bounded waits).
//
// Kernel module: loaded only by gate.ts (main.ts `gate ...`) and the corpus recorder, never by a trial.

import { existsSync, readFileSync, realpathSync, rmSync } from "node:fs";
import { join } from "node:path";
import { currentBrief, DEADLOCK_SCRIPTS, hasMade, runFauxTrial, settled, SMOKE_SCRIPTS, undecidedRequests } from "./faux.ts";
import type { FauxAction, FauxScript, FauxScripts, FauxTurn } from "./faux.ts";
import type { HookObserver } from "./hooks.ts";
import { OptionError } from "./options.ts";
import { RuleConfigError } from "./registry.ts";
import type { Scheduler } from "./scheduler.ts";

// ---------------------------------------------------------------------------------------------------------
// `busy`: one trial that uses every forum tool at least once
// ---------------------------------------------------------------------------------------------------------

const act = (tool: string, input: { readonly [key: string]: unknown } = {}): FauxAction => ({ calls: [{ tool, input }] });
const say = (text: string): FauxAction => ({ text });

const BUSY_TASKS = ["K1", "K2", "K3"] as const;
/** The manager stops waiting after this many `wait` calls, so the trial ends under every value. */
const BUSY_WAITS_MAX = 30;

const BUSY_PLAN = {
	tasks: BUSY_TASKS.map((id, i) => ({
		title: `Busy file ${id}`,
		goal: `Write BUSY_${id}.md and check that it is there.`,
		instructions: `Write BUSY_${id}.md, check it with a shell command, post in your thread, then close ${id} with the check as evidence.`,
		owner: `m${i + 1}`,
		collaborators: [],
		depends_on: id === "K3" ? ["K1"] : [],
		files: [`BUSY_${id}.md`],
		labels: ["busy"],
	})),
	team: [
		{ name: "m1", role_card: "implementer" },
		{ name: "m2", role_card: "implementer" },
		{ name: "m3", role_card: "tester" },
	],
	threads: BUSY_TASKS.map((id) => ({ type: "work", title: `Work on ${id}`, goal: `Discussion of ${id}.`, tasks: [id] })),
};

/** Threads the agent has seen (T1, the general thread, first). */
function threadsSeen(seen: string): string[] {
	const ids = new Set<string>(["T1"]);
	for (const m of seen.matchAll(/\b(T\d+)\b/g)) ids.add(m[1]!);
	return [...ids].sort((a, b) => Number(a.slice(1)) - Number(b.slice(1)));
}

export const busyManager: FauxScript = (t) => {
	if (!hasMade(t, "submit_plan")) return act("submit_plan", BUSY_PLAN);
	if (t.lastResults.find((r) => r.tool === "submit_plan")?.isError) return say("The plan was refused.");
	if (!hasMade(t, "read_thread")) return { calls: [{ tool: "read_thread", input: { thread: "T1" } }, { tool: "list_threads", input: {} }] };
	if (!hasMade(t, "post")) return act("post", { thread: "T1", text: "@m1 @m2 @m3 the plan is in; post in your task's thread when you are done.", kind: "note" });
	if (!hasMade(t, "amend_plan"))
		return act("amend_plan", {
			add_tasks: [{ title: "Busy review", goal: "Review the busy files.", files: ["REVIEW.md"], labels: ["review"] }],
			update_tasks: [{ id: "K2", title: "Busy file K2 (updated)" }],
		});
	if (!hasMade(t, "open_thread")) return act("open_thread", { type: "work", title: "Review", goal: "Review of the busy files.", tasks: [] });
	const requests = undecidedRequests(t);
	if (requests.length > 0) return { calls: requests.map((id, i) => ({ tool: "decide", input: { request: id, decision: i % 2 === 0 ? "approve" : "reject", note: "scripted" } })) };
	const waits = t.made.filter((c) => c.tool === "wait").length;
	if (!settled(t.seen, BUSY_TASKS) && waits < BUSY_WAITS_MAX) {
		if (t.made.at(-1)?.tool === "wait") return act("list_tasks");
		return act("wait", { timeout_sec: 600 });
	}
	if (!hasMade(t, "amend_plan", (i) => Array.isArray(i.cancel_tasks)))
		return act("amend_plan", { cancel_tasks: [{ id: "K4", reason: "Not needed after all." }], add_members: [] });
	const open = threadsSeen(t.seen).filter((id) => id !== "T1" && !hasMade(t, "close_thread", (i) => i.thread === id));
	if (open.length > 0 && !hasMade(t, "close_thread")) return { calls: open.map((id) => ({ tool: "close_thread", input: { thread: id, summary: "Busy work done." } })) };
	return say("Done: the busy trial is over.");
};

export const busyMember: FauxScript = (t) => {
	const brief = currentBrief(t.seen);
	if (!hasMade(t, "read_thread")) return { calls: [{ tool: "read_thread", input: { thread: "T1" } }, { tool: "list_tasks", input: {} }] };
	if (t.agent === "m2" && !hasMade(t, "propose_task")) return act("propose_task", { title: "Extra check", goal: "Check the busy files twice.", depends_on: ["K2"], files: [] });
	if (t.agent === "m3" && !hasMade(t, "claim_task") && t.seen.includes("K4")) return act("claim_task", { task: "K4" });
	if (t.agent === "m1" && !hasMade(t, "join_thread")) return act("join_thread", { thread: "T3" });
	if (brief === null) return hasMade(t, "wait") ? say("I have no task.") : act("wait", { timeout_sec: 60 });
	const task = brief.task;
	const thread = brief.thread ?? "T1";
	const file = `BUSY_${task}.md`;
	const check = `test -s ${file} && echo "${task} ok"`;
	// Idle turns (H-10, `member.idle`): a turn that ends in text while the task is in progress; the kernel nudges.
	const thinking = `Thinking about ${task}.`;
	const idleTurns = t.agent === "m1" ? 1 : 2;
	if (!hasMade(t, "write", (i) => i.path === file) && t.seen.split(thinking).length - 1 < idleTurns) return say(thinking);
	if (!hasMade(t, "write", (i) => i.path === file)) return act("write", { path: file, content: `written by ${t.agent} for ${task}\n` });
	if (!hasMade(t, "bash", (i) => i.command === check)) return act("bash", { command: check });
	if (!hasMade(t, "post", (i) => String(i.text ?? "").startsWith(`${task}:`)))
		return act("post", { thread, text: `${task}: wrote ${file}; @manager the check passed.`, kind: t.agent === "m2" ? "question" : "note" });
	if (!hasMade(t, "close_task", (i) => i.task === task)) return act("close_task", { task, summary: `Wrote ${file}.`, evidence: `$ ${check}\n${task} ok` });
	return say(`Done with ${task}.`);
};

export const BUSY_SCRIPTS: FauxScripts = { manager: busyManager, members: { "*": busyMember } };

// ---------------------------------------------------------------------------------------------------------
// The scenarios
// ---------------------------------------------------------------------------------------------------------

/** The scripts a scenario can run. */
export const GATE_SCRIPTS = { smoke: SMOKE_SCRIPTS, deadlock: DEADLOCK_SCRIPTS, busy: BUSY_SCRIPTS } as const;
export type GateScriptName = keyof typeof GATE_SCRIPTS;

/** One scripted scenario: a script, the `--set` entries it runs under, and the commit policy. */
export interface GateScenario {
	readonly name: string;
	readonly script: GateScriptName;
	readonly set: readonly string[];
	readonly commitPolicy: "commit" | "leave";
}

const scenario = (name: string, script: GateScriptName, set: readonly string[] = [], commitPolicy: "commit" | "leave" = "commit"): GateScenario => ({ name, script, set, commitPolicy });

/**
 * Every scenario, in order. The `--set` entries use only keys of v000-base (rules and kernel options); a scenario whose
 * entries do not apply to a version folder fails to start there, and gate step 9 then compares the two errors.
 */
export const GATE_SCENARIOS: readonly GateScenario[] = [
	scenario("smoke", "smoke"),
	scenario("smoke-close-evidence", "smoke", ["forum.task.close=evidence", "forum.task.start=deps_done"]),
	scenario("smoke-close-manager", "smoke", ["forum.task.close=manager", "forum.member.idle=tell_manager"]),
	scenario("smoke-participants", "smoke", ["forum.thread.read=participants", "forum.thread.post=participants", "thread_types.work.thread.notify=digest"]),
	scenario("smoke-isolated", "smoke", ["forum.workspace=isolated", "forum.team.spawn=upfront", "forum.task.files=owned"]),
	scenario("smoke-live-one", "smoke", ["forum.team.max_live=1", "forum.trial.end=all_tasks_closed"], "leave"),
	scenario("smoke-loose", "smoke", ["forum.manager.edits=true", "forum.role.tools=ignore", "thread_types.general.thread.notify=all"]),
	scenario("deadlock", "deadlock"),
	scenario("deadlock-digest", "deadlock", ["thread_types.general.thread.notify=digest", "forum.member.idle=tell_manager"]),
	scenario("busy", "busy"),
	scenario("busy-propose", "busy", ["forum.plan.amend=propose", "forum.member.idle=tell_manager"]),
	scenario("busy-any-claim", "busy", ["forum.plan.amend=any", "forum.task.assign=self_claim"]),
	scenario("busy-open", "busy", ["forum.thread.create=open", "forum.thread.read=participants", "thread_types.work.thread.join=open"]),
	scenario("busy-request", "busy", ["forum.thread.create=request", "forum.task.close=manager", "thread_types.work.thread.max_members=2"]),
	scenario("busy-isolated", "busy", ["forum.workspace=isolated", "forum.task.start=deps_done", "forum.team.max=3"]),
];

/**
 * The scenarios gate step 9 runs, twice each (runs A and B), on the real clock: one of each kind of trial the corpus
 * covers (`deadlock` is left out: its end waits for the kernel's quiescence check on a 30-second tick). About a second
 * each on the faux provider.
 */
export const EQUIVALENCE_SCENARIOS: readonly GateScenario[] = GATE_SCENARIOS.filter((s) =>
	["smoke", "smoke-close-manager", "smoke-participants", "smoke-isolated", "busy", "busy-propose", "busy-request"].includes(s.name),
);

export interface ScenarioRunOptions {
	/** The trial's clock (default the real one). */
	readonly scheduler?: Scheduler;
	/** Observes every handler evaluation (the corpus recorder). */
	readonly observe?: HookObserver;
	/** Extra `--set` entries after the scenario's own. */
	readonly set?: readonly string[];
	/** The trial's wall clock in seconds (default 600). */
	readonly wallClockSec?: number;
}

/** What a scenario run left: its trace and summary as text, or the configuration error that stopped it. */
export interface ScenarioRun {
	readonly name: string;
	/** The forum.jsonl text ("" when the trial did not start). */
	readonly trace: string;
	/** The summary.json text, or null. */
	readonly summary: string | null;
	/** The error that kept the trial from running, or null. */
	readonly error: string | null;
	/** The error is a configuration refusal (a `--set` entry or rule the version does not accept: RuleConfigError,
	 * OptionError), not a crash. */
	readonly configError: boolean;
	/** The scratch repository, output and work folders (removed after the run; kept for normalising paths). */
	readonly roots: { readonly repo: string; readonly out: string; readonly work: string } | null;
}

/** Runs one scenario against a version folder and removes its scratch folders. */
export async function runGateScenario(s: GateScenario, versionDir: string, o: ScenarioRunOptions = {}): Promise<ScenarioRun> {
	let r: { outDir: string; repo: string; workDir: string };
	try {
		r = await runFauxTrial({
			versionDir,
			set: [...s.set, ...(o.set ?? [])],
			ruleModes: [],
			scripts: GATE_SCRIPTS[s.script],
			repoFiles: { "README.md": `A scratch repository for the gate scenario ${s.name}.\n` },
			instruction: "Do the task.",
			wallClockSec: o.wallClockSec ?? 600,
			commitPolicy: s.commitPolicy,
			...(o.scheduler !== undefined ? { scheduler: o.scheduler } : {}),
			...(o.observe !== undefined ? { observe: o.observe } : {}),
		});
	} catch (e) {
		const configError = e instanceof RuleConfigError || e instanceof OptionError;
		return { name: s.name, trace: "", summary: null, error: e instanceof Error ? e.message : String(e), configError, roots: null };
	}
	const read = (f: string) => (existsSync(join(r.outDir, f)) ? readFileSync(join(r.outDir, f), "utf8") : null);
	const run: ScenarioRun = { name: s.name, trace: read("forum.jsonl") ?? "", summary: read("summary.json"), error: null, configError: false, roots: { repo: r.repo, out: r.outDir, work: r.workDir } };
	for (const d of [r.repo, r.outDir, r.workDir]) rmSync(d, { recursive: true, force: true });
	return run;
}

/**
 * A scheduler whose clock runs `factor` times faster than the real one (timers are scaled the same way), so a trial
 * of about a second covers several `clock.tick`s (TICK_SEC). Used by the corpus recorder only: wall clocks, waits and
 * request timeouts all run fast too.
 */
export function fastScheduler(factor: number): Scheduler {
	const t0 = Date.now();
	return {
		now: () => t0 + (Date.now() - t0) * factor,
		setTimeout: (fn, ms) => setTimeout(fn, Math.max(0, ms) / factor),
		clearTimeout: (h) => clearTimeout(h as NodeJS.Timeout),
	};
}

// ---------------------------------------------------------------------------------------------------------
// Normalised traces (gate step 9)
// ---------------------------------------------------------------------------------------------------------

const ISO_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$/;
/** Fields that vary from run to run without saying anything about behaviour. */
const VOLATILE = new Set(["seq", "at", "opened_at", "closed_at", "started_at", "ended_at", "spawned_at", "message_seq", "tool_call_id", "spawned_by", "duration_sec", "ms"]);

export interface NormaliseOptions {
	/** Scratch folders to replace with `<repo>`, `<out>`, `<work>`. */
	readonly roots?: { readonly [name: string]: string } | null;
	/** Rule keys to remove from the trial's rulebook (`trial_started.rulebook`): the keys run B adds at their defaults. */
	readonly dropKeys?: readonly string[];
}

function normaliseValue(x: unknown, roots: ReadonlyArray<readonly [string, string]>): unknown {
	if (Array.isArray(x)) return x.map((v) => normaliseValue(v, roots));
	if (typeof x === "object" && x !== null) {
		const out: { [k: string]: unknown } = {};
		for (const k of Object.keys(x).sort()) if (!VOLATILE.has(k)) out[k] = normaliseValue((x as { [k: string]: unknown })[k], roots);
		return out;
	}
	if (typeof x === "string") {
		if (ISO_TIME.test(x)) return "<time>";
		let s = x;
		for (const [name, p] of roots) s = s.split(p).join(`<${name}>`);
		// Ids numbered in arrival order (posts, requests, tasks and threads members create) depend on how the parallel
		// members interleave: the number is dropped, the letter kept.
		return s.replace(/\btool:\d+:[a-z0-9]+\b/g, "<tool-call>").replace(/\b([PRKT])\d+\b/g, "$1#");
	}
	return x;
}

/**
 * A trace (forum.jsonl text) as a list of canonical event texts, in trace order: every volatile field (seq, times, ids
 * of tool calls) removed, scratch paths replaced, object keys sorted; in `trial_started`, the version's identity and the
 * kernel's hash are removed and `dropKeys` taken out of the rulebook.
 */
export function normaliseTrace(trace: string, o: NormaliseOptions = {}): string[] {
	const roots: Array<readonly [string, string]> = [];
	for (const [name, p] of Object.entries(o.roots ?? {})) {
		roots.push([name, p]);
		try {
			const real = realpathSync(p);
			if (real !== p) roots.push([name, real]);
		} catch {
			/* gone */
		}
	}
	roots.sort((a, b) => b[1].length - a[1].length);
	const drop = new Set(o.dropKeys ?? []);
	const out: string[] = [];
	for (const line of trace.split("\n")) {
		if (line.trim() === "") continue;
		const ev = JSON.parse(line) as { [k: string]: unknown };
		if (ev.kind === "trial_started") {
			delete ev.version;
			delete ev.kernel;
			const rb = ev.rulebook as { forum?: { [k: string]: unknown }; thread_types?: { [t: string]: { [k: string]: unknown } } } | undefined;
			if (rb !== undefined) {
				for (const k of drop) delete rb.forum?.[k];
				for (const values of Object.values(rb.thread_types ?? {})) for (const k of drop) delete values[k];
			}
		}
		out.push(JSON.stringify(normaliseValue(ev, roots)));
	}
	return out;
}

/**
 * Compares two normalised traces as multisets of events (scripted members run in parallel, so events of different
 * agents may interleave differently from run to run). Returns null when they hold the same events, else the first
 * event, in trace order, that one has and the other has not.
 */
export function firstDifference(a: readonly string[], b: readonly string[]): { readonly side: "A" | "B"; readonly index: number; readonly event: string } | null {
	/** Indices of `xs` whose event occurs more often in `xs` (up to that index) than in `ys` altogether. */
	const surplus = (xs: readonly string[], ys: readonly string[]): number[] => {
		const budget = new Map<string, number>();
		for (const e of ys) budget.set(e, (budget.get(e) ?? 0) + 1);
		const out: number[] = [];
		for (const [i, e] of xs.entries()) {
			const n = budget.get(e) ?? 0;
			if (n > 0) budget.set(e, n - 1);
			else out.push(i);
		}
		return out;
	};
	const onlyA = surplus(a, b);
	const onlyB = surplus(b, a);
	if (onlyA.length === 0 && onlyB.length === 0) return null;
	if (onlyB.length === 0 || (onlyA.length > 0 && onlyA[0]! <= onlyB[0]!)) return { side: "A", index: onlyA[0]!, event: a[onlyA[0]!]! };
	return { side: "B", index: onlyB[0]!, event: b[onlyB[0]!]! };
}
