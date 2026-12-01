// The prompt corpus (phase 1 W0.7, test Q-M0-4): every text src/prompts.ts produces, over the matrix of the test
// plan, saved so that M2 (prompts -> templates) can be checked byte for byte against today's output (Q-M2-1).
//
// This module holds three things, kept apart so M2 can swap one of them:
//   - the matrix: cases(), each case a stable id, the producing function's name and its exact arguments;
//   - PRODUCERS: how each case becomes text, today by calling the real exported functions (no copy of prompt
//     logic; the one exception is the "[rulebook] " prefix of the min-team re-prompt, which the manager loop writes
//     inline and does not export; its reason comes from the rule budget.min_workers_total.ts, through testing.ts);
//   - the saved file corpus.json and its codec (encodeCorpus, decodeCorpus, loadCorpus).
// See README.md in this folder.

import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { TrialState } from "../../src/limits.ts";
import { callHandler, makeState } from "../../src/testing.ts";
import minWorkersTotal from "../../../versions/v000-base0/rules/budget.min_workers_total.ts";
import type { Assignment, ForumEvent, Thread } from "../../src/forum.ts";
import { Forum } from "../../src/forum.ts";
import { authoritySystemPrompt, digest, WORKER_NUDGE, workerFirstPrompt, workerSystemPrompt } from "../../src/prompts.ts";
import type { Rulebook } from "../../src/rulebook.ts";
import { parseRulebook } from "../../src/rulebook.ts";
import type { CommitPolicy } from "../../src/trial.ts";

export const CORPUS_PATH = join(import.meta.dirname, "corpus.json");
export const CORPUS_FORMAT = "decorum-prompt-corpus/1";

// ---------- the matrix ----------

/** The dimensions of Q-M0-4, in id order. Each value maps to rulebook YAML (or a commit policy) below. */
export const DIMENSIONS = {
	workspace: ["shared", "isolated"],
	authority: ["manager", "player"],
	closing: ["self", "evidence"],
	visibility: ["all", "participants"],
	posting: ["all", "participants"],
	commit: ["commit", "leave"],
	team: ["none", "at-least", "at-most", "between", "exactly"],
	limits: ["set", "null"],
	norms: ["empty", "set"],
} as const;

export type Cell = { [K in keyof typeof DIMENSIONS]: (typeof DIMENSIONS)[K][number] };

/** Team range -> budget.min_workers_total and budget.max_workers_total (workerRange in rulebook.ts). */
export const TEAM: Record<Cell["team"], { min_workers_total: number; max_workers_total: number | null }> = {
	none: { min_workers_total: 0, max_workers_total: null },
	"at-least": { min_workers_total: 3, max_workers_total: null },
	"at-most": { min_workers_total: 0, max_workers_total: 6 },
	between: { min_workers_total: 3, max_workers_total: 6 },
	exactly: { min_workers_total: 4, max_workers_total: 4 },
};

/** Limits -> the two nullable budget limits; max_live_workers cannot be null and stays at base-0's 4. */
export const LIMITS: Record<Cell["limits"], { usd_per_trial: number | null; wall_clock_sec: number | null }> = {
	set: { usd_per_trial: 10, wall_clock_sec: 9000 },
	null: { usd_per_trial: null, wall_clock_sec: null },
};

/** Norms -> the rulebook's norms text (a YAML block scalar ends with a newline; describeRules trims it). */
export const NORMS: Record<Cell["norms"], string> = {
	empty: "",
	set: "Prefer small, reviewed changes.\nSay so in your thread before you delete a file.\n",
};

export const REPO = "/app";
export const WORKER_MODEL = "moonshotai/kimi-k2.7-code";
export const WORKER_NAME = "w1";
export const WORKTREE = "/work/worktrees/w1";
export const BRANCH = "decorum/w1";
export const STATUS_LINE = "Workers: w1 working, w2 finished, w3 stopped.";

/** Every cell of the matrix, in a fixed order (the first dimension varies slowest). */
export function cells(): Cell[] {
	let out: Array<Record<string, string>> = [{}];
	for (const [key, values] of Object.entries(DIMENSIONS)) {
		out = out.flatMap((partial) => values.map((v) => ({ ...partial, [key]: v })));
	}
	return out as Cell[];
}

export function cellId(c: Cell): string {
	return Object.keys(DIMENSIONS).map((k) => `${k}=${c[k as keyof Cell]}`).join(",");
}

/** The cell's rulebook, read by the real parser from the rulebook text a user would write (JSON is YAML). */
export function rulebookFor(c: Cell): Rulebook {
	const text = JSON.stringify({
		visibility: c.visibility,
		posting: c.posting,
		workspace: c.workspace,
		closing: c.closing,
		authority: c.authority,
		budget: { ...LIMITS[c.limits], max_live_workers: 4, ...TEAM[c.team] },
		norms: NORMS[c.norms],
	});
	return parseRulebook(text, `corpus ${cellId(c)}`);
}

/** A fixed forum at fixed times: thread T1 with w1 assigned, T2 with w2 (no persona, no goal), and every kind
 * of event. Objects are copied when made, so later events do not change them. */
function forumFixture(): { thread: Thread; assignment: Assignment; bareThread: Thread; bareAssignment: Assignment; events: ForumEvent[] } {
	let tick = Date.parse("2026-01-01T00:00:00.000Z");
	const f = new Forum({ now: () => new Date((tick += 1000)) });
	const t1 = f.openThread("authority", "Async API", "R2, R3 pass");
	const a1 = f.assign(t1.id, WORKER_NAME, "A careful Python engineer who proves every change with a test.", "Implement R2 and R3.\n\nR2: parse() accepts bytes.\nR3: parse_async() mirrors parse().\n\nFiles you own: src/parse.py. Verify with: pytest tests/test_parse.py");
	const thread = structuredClone(t1);
	const assignment = structuredClone(a1);
	const t2 = f.openThread("authority", "Tests", "");
	const a2 = f.assign(t2.id, "w2", "", "Write the tests for R2 and R3.");
	const bareThread = structuredClone(t2);
	const bareAssignment = structuredClone(a2);
	f.post(t1.id, WORKER_NAME, "parse() now takes bytes.\n@w2 the signature is parse(data: str | bytes).");
	f.finish("w2", "finished", "Tests written; 4 pass.", "pytest tests/test_parse.py\n4 passed in 0.12s");
	f.refusal(WORKER_NAME, "post", "posting", "Under this rulebook you may post only in threads you participate in.");
	f.note("runtime", "w3 was stopped: the trial's budget ran out.");
	f.finish(WORKER_NAME, "stopped", "");
	f.closeThread(t2.id, "Tests merged.");
	return { thread, assignment, bareThread, bareAssignment, events: structuredClone(f.events) };
}

// ---------- the cases ----------

export type Producer = "authoritySystemPrompt" | "workerSystemPrompt" | "workerFirstPrompt" | "digest" | "WORKER_NUDGE" | "minTeamReprompt";

export interface CorpusCase {
	id: string;
	fn: Producer;
	/** The exact arguments the producer is called with. */
	args: unknown[];
}

/** How each case becomes text: the real exported functions of src/ (M2 replaces these with template renders). */
export const PRODUCERS: Record<Producer, (...args: any[]) => string> = {
	authoritySystemPrompt: (rb: Rulebook, opts: { repo: string; workerModel: string; commitPolicy?: CommitPolicy }) => authoritySystemPrompt(rb, opts),
	workerSystemPrompt: (rb: Rulebook, opts: Parameters<typeof workerSystemPrompt>[1]) => workerSystemPrompt(rb, opts),
	workerFirstPrompt: (a: Assignment) => workerFirstPrompt(a),
	digest: (events: ForumEvent[], status?: string) => digest(events, status),
	WORKER_NUDGE: () => WORKER_NUDGE,
	// manager_loop.ts (authorityLoop) sends the authority back with `[rulebook] ${reason}` when it ends the trial
	// with fewer than min_workers_total workers started; the reason is the trial.end refusal of the rule
	// budget.min_workers_total (v000-base0), with every started worker a member of the state view.
	minTeamReprompt: (rb: Rulebook, s: TrialState) => {
		const members = Array.from({ length: s.totalWorkers }, (_, i) => ({ name: `w${i + 1}`, state: "idle" as const }));
		const d = callHandler(minWorkersTotal, "trial.end", {}, makeState({ members }), rb.budget.min_workers_total);
		if (d.outcome !== "refuse") throw new Error("minTeamReprompt case: budget.min_workers_total allowed the end; the case is wrong");
		return `[rulebook] ${d.reason}`;
	},
};

export function produce(c: CorpusCase): string {
	return PRODUCERS[c.fn](...c.args);
}

/** The expected number of cases of each producer; the test asserts these so a shrunken matrix fails. */
export const MATRIX_SIZE = cells().length; // 2*2*2*2*2*2*5*2*2 = 1280
export const EXPECTED_COUNTS: Record<Producer, number> = {
	// the matrix, plus commit policy omitted (RuntimeOptions.commitPolicy unset)
	authoritySystemPrompt: MATRIX_SIZE + 1,
	// the matrix with a branch (shared and isolated) and without one (shared only), plus commit policy omitted
	// and a persona and goal left empty
	workerSystemPrompt: MATRIX_SIZE + MATRIX_SIZE / 2 + 2,
	workerFirstPrompt: 2,
	digest: 4,
	WORKER_NUDGE: 1,
	minTeamReprompt: 6,
};

export function cases(): CorpusCase[] {
	const fx = forumFixture();
	const out: CorpusCase[] = [];
	const base = parseRulebook("", "corpus base-0");
	for (const c of cells()) {
		const rb = rulebookFor(c);
		const id = cellId(c);
		out.push({ id: `authority:${id}`, fn: "authoritySystemPrompt", args: [rb, { repo: REPO, workerModel: WORKER_MODEL, commitPolicy: c.commit }] });
		const isolated = c.workspace === "isolated";
		const cwd = isolated ? WORKTREE : REPO;
		// The runtime gives a branch exactly when the workspace is isolated. A shared workspace is also recorded
		// with a branch given (the prompt must ignore it). An isolated workspace without a branch is not recorded:
		// the runtime never produces it and the text would contain "branch undefined".
		out.push({ id: `worker:${id},branch=yes`, fn: "workerSystemPrompt", args: [rb, { name: WORKER_NAME, cwd, branch: BRANCH, thread: fx.thread, assignment: fx.assignment, commitPolicy: c.commit }] });
		if (!isolated) out.push({ id: `worker:${id},branch=no`, fn: "workerSystemPrompt", args: [rb, { name: WORKER_NAME, cwd, thread: fx.thread, assignment: fx.assignment, commitPolicy: c.commit }] });
	}
	out.push({ id: "authority:base-0,commit=omitted", fn: "authoritySystemPrompt", args: [base, { repo: REPO, workerModel: WORKER_MODEL }] });
	out.push({ id: "worker:base-0,commit=omitted,branch=no", fn: "workerSystemPrompt", args: [base, { name: WORKER_NAME, cwd: REPO, thread: fx.thread, assignment: fx.assignment }] });
	out.push({ id: "worker:base-0,persona=empty,goal=empty,branch=no", fn: "workerSystemPrompt", args: [base, { name: "w2", cwd: REPO, thread: fx.bareThread, assignment: fx.bareAssignment, commitPolicy: "commit" }] });
	out.push({ id: "workerFirstPrompt:multi-line", fn: "workerFirstPrompt", args: [fx.assignment] });
	out.push({ id: "workerFirstPrompt:one-line", fn: "workerFirstPrompt", args: [fx.bareAssignment] });
	const one = fx.events.filter((e) => e.kind === "post");
	out.push({ id: "digest:events=one,status=no", fn: "digest", args: [one] });
	out.push({ id: "digest:events=one,status=yes", fn: "digest", args: [one, STATUS_LINE] });
	out.push({ id: "digest:events=several,status=no", fn: "digest", args: [fx.events] });
	out.push({ id: "digest:events=several,status=yes", fn: "digest", args: [fx.events, STATUS_LINE] });
	out.push({ id: "WORKER_NUDGE", fn: "WORKER_NUDGE", args: [] });
	for (const team of ["at-least", "between", "exactly"] as const) {
		const rb = parseRulebook(JSON.stringify({ budget: TEAM[team] }), `corpus team=${team}`);
		const min = TEAM[team].min_workers_total;
		for (const started of [0, min - 1]) {
			const s: TrialState = { costUsd: 0, startedAtMs: 0, nowMs: 0, liveWorkers: 0, totalWorkers: started };
			out.push({ id: `minTeamReprompt:team=${team},started=${started}`, fn: "minTeamReprompt", args: [rb, s] });
		}
	}
	return out;
}

// ---------- the saved file ----------
//
// corpus.json stores every text split into lines; each distinct line is stored once in "lines", and each case is
// the list of its line numbers (runs of consecutive numbers written "a-b"). A case's text is its lines joined with
// "\n", exactly. The whole corpus is about 13 MB of text but about a hundred distinct lines, so the file stays small
// and a re-record diff shows which cases and which lines changed.

export interface SavedCorpus {
	format: string;
	note: string;
	cases: number;
	texts: number;
	bytes: number;
	lines: string[];
	text: Record<string, string>;
}

function compress(nums: number[]): string {
	const parts: string[] = [];
	for (let i = 0; i < nums.length; ) {
		let j = i;
		while (j + 1 < nums.length && nums[j + 1] === nums[j]! + 1) j++;
		parts.push(j > i ? `${nums[i]}-${nums[j]}` : `${nums[i]}`);
		i = j + 1;
	}
	return parts.join(",");
}

function expand(spec: string): number[] {
	if (spec === "") return [];
	return spec.split(",").flatMap((part) => {
		const m = /^(\d+)(?:-(\d+))?$/.exec(part);
		if (!m) throw new Error(`corpus: bad line list part "${part}"`);
		const a = Number(m[1]);
		const b = m[2] === undefined ? a : Number(m[2]);
		return Array.from({ length: b - a + 1 }, (_, k) => a + k);
	});
}

/** The corpus file's text for these case texts (id -> text), in case order. */
export function encodeCorpus(texts: Map<string, string>): string {
	const index = new Map<string, number>();
	const lines: string[] = [];
	const text: Record<string, string> = {};
	let bytes = 0;
	for (const [id, t] of texts) {
		bytes += Buffer.byteLength(t, "utf8");
		const nums = t.split("\n").map((line) => {
			let n = index.get(line);
			if (n === undefined) {
				n = lines.length;
				index.set(line, n);
				lines.push(line);
			}
			return n;
		});
		text[id] = compress(nums);
	}
	const head = {
		format: CORPUS_FORMAT,
		note: "Generated by test/prompt-corpus.test.ts with CORPUS_RECORD=1; do not edit. A case's text is lines[n] for each n of its list (a-b is the run a, a+1, ..., b), joined with a newline. See README.md.",
		cases: texts.size,
		texts: new Set(texts.values()).size,
		bytes,
	};
	const out = ["{"];
	for (const [k, v] of Object.entries(head)) out.push(`  ${JSON.stringify(k)}: ${JSON.stringify(v)},`);
	out.push('  "lines": [');
	lines.forEach((l, i) => out.push(`    ${JSON.stringify(l)}${i < lines.length - 1 ? "," : ""}`));
	out.push("  ],");
	out.push('  "text": {');
	const ids = Object.keys(text);
	ids.forEach((id, i) => out.push(`    ${JSON.stringify(id)}: ${JSON.stringify(text[id])}${i < ids.length - 1 ? "," : ""}`));
	out.push("  }");
	out.push("}");
	return `${out.join("\n")}\n`;
}

/** Every case id of a corpus file and its exact text, in file order. */
export function decodeCorpus(fileText: string): Map<string, string> {
	const saved = JSON.parse(fileText) as SavedCorpus;
	if (saved.format !== CORPUS_FORMAT) throw new Error(`corpus: format ${JSON.stringify(saved.format)}, expected ${CORPUS_FORMAT}`);
	const out = new Map<string, string>();
	for (const [id, spec] of Object.entries(saved.text)) {
		out.set(
			id,
			expand(spec)
				.map((n) => {
					const line = saved.lines[n];
					if (line === undefined) throw new Error(`corpus: case ${id} names line ${n}, which does not exist`);
					return line;
				})
				.join("\n"),
		);
	}
	return out;
}

export function loadCorpus(path = CORPUS_PATH): Map<string, string> {
	return decodeCorpus(readFileSync(path, "utf8"));
}
