// The golden-trace comparer (test plan, section 2). Two normalised goldens are equal when:
//
//   1. the ordered sequence of events attributed to each agent is equal;
//   2. the multiset of all events is equal;
//   3. the happens-before pairs (HAPPENS_BEFORE below) are the same, i.e. every pair that holds in one holds in the other;
//
// and, beside the trace, the summary, the agents' views (system-prompt hashes and delivered messages) and the final
// tree's file list are equal. Fields listed as additive for a comparison (the caller's `ignore`, and each mode's
// ADDITIVE_SUMMARY_FIELDS) are dropped from both sides first.
// Objects are compared with sorted keys: a refactor that writes the same fields in another order changes nothing.

import type { CallView, ForumView, Golden, TraceEntry } from "./normalise.ts";

export interface CompareOptions {
	/**
	 * Additive fields to ignore for this comparison, as dotted paths (arrays are entered element by element):
	 * `event` paths apply to every trace event (e.g. "assignment.plan"), `summary` paths to summary.json
	 * (e.g. "valid", "agents.usage.retries").
	 */
	ignore?: { event?: string[]; summary?: string[] };
	/** Leave out the agents' views (for a run whose model calls were not recorded, e.g. the CLI's). */
	skipViews?: boolean;
}

/** Stable JSON: object keys sorted. */
export function canonical(v: unknown): string {
	if (Array.isArray(v)) return `[${v.map(canonical).join(",")}]`;
	if (v && typeof v === "object") {
		return `{${Object.keys(v)
			.sort()
			.filter((k) => (v as Record<string, unknown>)[k] !== undefined)
			.map((k) => `${JSON.stringify(k)}:${canonical((v as Record<string, unknown>)[k])}`)
			.join(",")}}`;
	}
	return JSON.stringify(v);
}

/**
 * Fields added to a mode's summary.json after its goldens were pinned, ignored for that mode in every comparison
 * (test plan section 2: "fields listed as additive"; Q-M4-23). TR-7 (W4.19 part 2): the comparison modes'
 * summary.json gains `valid`, `validity` and `infra_reason`; their values are checked by test/trace.test.ts.
 */
export const ADDITIVE_SUMMARY_FIELDS: Readonly<Record<string, readonly string[]>> = {
	single: ["valid", "validity", "infra_reason"],
	vote: ["valid", "validity", "infra_reason"],
	"peer-review": ["valid", "validity", "infra_reason"],
};

function without(v: unknown, path: string[]): unknown {
	if (!path.length) return v;
	if (Array.isArray(v)) return v.map((x) => without(x, path));
	if (!v || typeof v !== "object") return v;
	const [head, ...rest] = path;
	const o = { ...(v as Record<string, unknown>) };
	if (!(head! in o)) return o;
	if (!rest.length) delete o[head!];
	else o[head!] = without(o[head!], rest);
	return o;
}

function withoutAll(v: unknown, paths: string[] | undefined): unknown {
	let out = v;
	for (const p of paths ?? []) out = without(out, p.split("."));
	return out;
}

// ---------- happens-before ----------

type Entry = TraceEntry & { id: string };

/** Each entry with its identity: <agent>#<index in the agent's sequence>. */
function identify(trace: TraceEntry[]): Entry[] {
	const n = new Map<string, number>();
	return trace.map((t) => {
		const k = n.get(t.agent) ?? 0;
		n.set(t.agent, k + 1);
		return { ...t, id: `${t.agent}#${k}` };
	});
}

const kind = (e: TraceEntry) => e.event.kind as string;
const field = (e: TraceEntry, ...path: string[]): unknown => path.reduce<unknown>((v, k) => (v && typeof v === "object" ? (v as Record<string, unknown>)[k] : undefined), e.event);

/** The thread an event belongs to, if any. */
function threadOf(e: TraceEntry): string | undefined {
	const t = field(e, "thread", "id") ?? field(e, "post", "thread") ?? field(e, "assignment", "thread") ?? field(e, "thread");
	return typeof t === "string" ? t : undefined;
}

/**
 * The fixed list of happens-before pairs. Each rule names pairs of events; a pair is recorded in the order it
 * occurred, so two traces agree on a rule only when every such pair occurs in the same order in both.
 */
export const HAPPENS_BEFORE: Array<{ name: string; describe: string; pairs: (es: Entry[]) => Array<[Entry, Entry]> }> = [
	{
		name: "refusal-then-agent",
		describe: "a refusal precedes the next event of the refused agent",
		pairs: (es) =>
			es.flatMap((e, i) => {
				if (kind(e) !== "refusal") return [];
				const next = es.slice(i + 1).find((x) => x.agent === e.agent);
				return next ? [[e, next] as [Entry, Entry]] : [];
			}),
	},
	{
		name: "open-then-thread",
		describe: "a thread's opening precedes every other event in that thread",
		pairs: (es) =>
			es.flatMap((e, i) => {
				if (kind(e) !== "thread_opened") return [];
				const t = threadOf(e);
				return es
					.slice(i + 1)
					.filter((x) => threadOf(x) === t)
					.map((x) => [e, x] as [Entry, Entry]);
			}),
	},
	{
		name: "assigned-then-worker",
		describe: "a worker's assignment precedes the worker's first event",
		pairs: (es) =>
			es.flatMap((e, i) => {
				if (kind(e) !== "assigned") return [];
				const w = field(e, "assignment", "worker");
				const first = es.slice(i + 1).find((x) => x.agent === w);
				return first ? [[e, first] as [Entry, Entry]] : [];
			}),
	},
	{
		name: "finished-vs-close",
		describe: "each assignment's end and the close of its thread occur in the same order",
		pairs: (es) => {
			const out: Array<[Entry, Entry]> = [];
			for (let i = 0; i < es.length; i++) {
				for (let j = i + 1; j < es.length; j++) {
					const [a, b] = [es[i]!, es[j]!];
					const ka = kind(a);
					const kb = kind(b);
					if (((ka === "finished" && kb === "thread_closed") || (ka === "thread_closed" && kb === "finished")) && threadOf(a) === threadOf(b)) out.push([a, b]);
				}
			}
			return out;
		},
	},
	{
		name: "stop-vs-finished",
		describe: "a trial stop (a kernel refusal) and each assignment's end occur in the same order",
		pairs: (es) => {
			const out: Array<[Entry, Entry]> = [];
			for (let i = 0; i < es.length; i++) {
				for (let j = i + 1; j < es.length; j++) {
					const [a, b] = [es[i]!, es[j]!];
					const stop = (x: Entry) => kind(x) === "refusal" && x.agent === "kernel";
					if ((stop(a) && kind(b) === "finished") || (kind(a) === "finished" && stop(b))) out.push([a, b]);
				}
			}
			return out;
		},
	},
];

// Schema 2 (forum mode from M4): the pairs above that name schema 1 kinds find none; these find schema 2's.
HAPPENS_BEFORE.push(
	{
		name: "refused-decision-then-agent",
		describe: "a refused or deferred action's decision precedes the next event of the agent that acted",
		pairs: (es) =>
			es.flatMap((e, i) => {
				if (kind(e) !== "decision" || !["refuse", "defer"].includes(String(field(e, "effect")))) return [];
				const next = es.slice(i + 1).find((x) => x.agent === e.agent);
				return next ? [[e, next] as [Entry, Entry]] : [];
			}),
	},
	{
		name: "plan-then-spawn",
		describe: "the accepted plan precedes every member's spawn",
		pairs: (es) => {
			const p = es.findIndex((e) => kind(e) === "plan_submitted");
			if (p < 0) return [];
			// recorded in the order the two occurred
			return es.flatMap((e, i) => (kind(e) === "member_spawned" ? [(p < i ? [es[p]!, e] : [e, es[p]!]) as [Entry, Entry]] : []));
		},
	},
	{
		name: "start-then-close",
		describe: "a task's start precedes its close",
		pairs: (es) =>
			es.flatMap((e, i) => {
				if (kind(e) !== "task_started") return [];
				const close = es.slice(i + 1).find((x) => kind(x) === "task_closed" && field(x, "task") === field(e, "task"));
				return close ? [[e, close] as [Entry, Entry]] : [];
			}),
	},
	{
		name: "stop-vs-close",
		describe: "a trial stop (limit_stop) and each task's close occur in the same order",
		pairs: (es) => {
			const out: Array<[Entry, Entry]> = [];
			for (let i = 0; i < es.length; i++) {
				for (let j = i + 1; j < es.length; j++) {
					const [a, b] = [es[i]!, es[j]!];
					if ((kind(a) === "limit_stop" && kind(b) === "task_closed") || (kind(a) === "task_closed" && kind(b) === "limit_stop")) out.push([a, b]);
				}
			}
			return out;
		},
	},
);

export function happensBefore(trace: TraceEntry[]): string[] {
	const es = identify(trace);
	return HAPPENS_BEFORE.flatMap((r) => r.pairs(es).map(([a, b]) => `${r.name}: ${a.id} < ${b.id}`)).sort();
}

// ---------- the comparison ----------

function firstDiff(a: unknown, b: unknown, path = ""): string | null {
	if (canonical(a) === canonical(b)) return null;
	if (Array.isArray(a) && Array.isArray(b)) {
		for (let i = 0; i < Math.max(a.length, b.length); i++) {
			const d = firstDiff(a[i], b[i], `${path}[${i}]`);
			if (d) return d;
		}
	} else if (a && b && typeof a === "object" && typeof b === "object" && !Array.isArray(a) && !Array.isArray(b)) {
		for (const k of [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()) {
			const d = firstDiff((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k], path ? `${path}.${k}` : k);
			if (d) return d;
		}
	}
	const show = (v: unknown) => (v === undefined ? "(missing)" : canonical(v).slice(0, 300));
	return `${path || "(root)"}: expected ${show(a)}, got ${show(b)}`;
}

function bySeqAgent(trace: TraceEntry[]): Map<string, string[]> {
	const m = new Map<string, string[]>();
	for (const t of trace) {
		if (!m.has(t.agent)) m.set(t.agent, []);
		m.get(t.agent)!.push(canonical(t.event));
	}
	return m;
}

/** Every difference between a golden and a fresh normalised run; empty when they are equal. */
export function compare(golden: Golden, actual: Golden, opts: CompareOptions = {}): string[] {
	const diffs: string[] = [];
	if (golden.format !== actual.format) diffs.push(`format: expected ${golden.format}, got ${actual.format}`);
	if (golden.mode !== actual.mode) diffs.push(`mode: expected ${golden.mode}, got ${actual.mode}`);
	const strip = (t: TraceEntry[]) => t.map((e) => ({ agent: e.agent, event: withoutAll(e.event, opts.ignore?.event) as Record<string, unknown> }));
	const g = strip(golden.trace);
	const a = strip(actual.trace);

	// 1. per-agent ordered sequences
	const ga = bySeqAgent(g);
	const aa = bySeqAgent(a);
	for (const agent of [...new Set([...ga.keys(), ...aa.keys()])].sort()) {
		const x = ga.get(agent) ?? [];
		const y = aa.get(agent) ?? [];
		if (x.length === y.length && x.every((s, i) => s === y[i])) continue;
		const i = x.findIndex((s, k) => s !== y[k]);
		const at = i < 0 ? x.length : i;
		diffs.push(`trace, agent ${agent}: sequences differ at event ${at} (${x.length} expected, ${y.length} got): expected ${x[at]?.slice(0, 300) ?? "(none)"}, got ${y[at]?.slice(0, 300) ?? "(none)"}`);
	}
	// 2. the multiset of all events
	const ms = (t: TraceEntry[]) => t.map((e) => canonical(e)).sort();
	const gm = ms(g);
	const am = ms(a);
	if (canonical(gm) !== canonical(am)) {
		const missing = gm.filter((x) => !am.includes(x));
		const extra = am.filter((x) => !gm.includes(x));
		diffs.push(`trace: the multisets of events differ (${gm.length} expected, ${am.length} got)${missing.length ? `; missing ${missing[0]!.slice(0, 300)}` : ""}${extra.length ? `; extra ${extra[0]!.slice(0, 300)}` : ""}`);
	}
	// 3. happens-before
	const gh = happensBefore(g);
	const ah = new Set(happensBefore(a));
	const ghs = new Set(gh);
	const lost = gh.filter((p) => !ah.has(p));
	const gained = [...ah].filter((p) => !ghs.has(p));
	if (lost.length || gained.length) diffs.push(`trace: happens-before pairs differ${lost.length ? `; no longer holds: ${lost.slice(0, 3).join("; ")}` : ""}${gained.length ? `; newly holds: ${gained.slice(0, 3).join("; ")}` : ""}`);

	// beside the trace
	const summaryIgnore = [...(opts.ignore?.summary ?? []), ...(ADDITIVE_SUMMARY_FIELDS[golden.mode] ?? [])];
	const sd = firstDiff(withoutAll(golden.summary, summaryIgnore), withoutAll(actual.summary, summaryIgnore));
	if (sd) diffs.push(`summary: ${sd}`);
	for (const agent of opts.skipViews ? [] : [...new Set([...Object.keys(golden.views), ...Object.keys(actual.views)])].sort()) {
		const d = firstDiff(golden.views[agent] as CallView[] | ForumView | undefined, actual.views[agent] as CallView[] | ForumView | undefined, agent);
		if (d) diffs.push(`views: ${d}`);
	}
	const td = firstDiff(golden.tree, actual.tree, "tree");
	if (td) diffs.push(td);
	return diffs;
}
