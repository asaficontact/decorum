// The golden-trace normaliser (test plan, section 2). It turns one trial's capture (forum.jsonl, summary.json, the
// model calls, the final tree) into the form a golden stores and the comparer compares:
//
//   - drops seq, at and every timestamp, duration, token count and cost;
//   - replaces thread, post and assignment ids with canonical ids, assigned in order of first appearance per owning
//     agent (T:authority:1, P:w2:1, A:w1:1), also where they appear inside text (message text, prompts, reasons);
//   - replaces temporary paths, commit hashes, pi tool-call ids, session file names and process ids with placeholders;
//   - replaces numbers inside kernel-written reason strings (refusal reasons, kernel notes) with <n>;
//   - attributes every event to an agent: kernel-written events to the agent that caused them, or to "kernel".
//
// Fields listed as additive for a comparison are dropped by the comparer (compare.ts), not here.

import { createHash } from "node:crypto";
import { realpathSync } from "node:fs";
import { tmpdir } from "node:os";
import type { LegacyEvent as ForumEvent } from "../../src/modes/legacy_trace.ts";
import type { Mode } from "../../src/trial.ts";
import type { Capture, Delivered, RawCall } from "./harness.ts";

export const GOLDEN_FORMAT = "decorum-golden/1";

/** pi tools whose output is not deterministic (ripgrep and fd walk the tree in parallel): only the call is kept. */
export const VOLATILE_TOOLS: readonly string[] = ["grep", "find"];

export interface TraceEntry {
	/** The agent the event is attributed to: its author, the agent that caused it, or "kernel". */
	agent: string;
	event: Record<string, unknown>;
}

/** One model call in a comparison mode: the normalised system prompt's SHA-256 and what was delivered. */
export interface CallView {
	system: string;
	delivered: Delivered[];
}

/**
 * One agent's view in forum mode. Forum messages reach an agent by steering, in a wait's result, or as a wake prompt,
 * and how they are grouped into model calls depends on timing (the authority's number of waits; whether a peer's post
 * arrives before or after a worker finished). So forum-mode views keep what does not depend on delivery: the
 * system prompts the agent ran under, and, in order, every message it was given that is not a forum delivery (its
 * first prompt, nudges, rulebook messages, and the results of its own tool calls other than wait).
 */
export interface ForumView {
	systems: string[];
	items: Delivered[];
}

export interface Golden {
	format: string;
	scenario: string;
	mode: Mode;
	/** Every forum event, normalised, in the recorded global order. */
	trace: TraceEntry[];
	summary: Record<string, unknown>;
	/** Exact per-call views (comparison modes) or delivery-insensitive views (forum mode), by agent. */
	views: Record<string, CallView[] | ForumView>;
	/** The repository's files after the trial. */
	tree: string[];
}

// ---------- text ----------

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export interface TextNormaliser {
	(text: string): string;
	/** Actual id -> canonical id. */
	ids: Map<string, string>;
}

/** Placeholders for paths, hashes and ids, and canonical forum ids, for every string of one trial. */
export function textNormaliser(roots: Record<string, string>, ids: Map<string, string>, schema2 = false): TextNormaliser {
	const pairs: Array<[string, string]> = Object.entries(roots).map(([name, p]) => [p, `<${name.replace(/~real$/, "")}>`]);
	pairs.sort((a, b) => b[0].length - a[0].length);
	const tmpRoots = new Set<string>([tmpdir()]);
	try {
		tmpRoots.add(realpathSync(tmpdir()));
	} catch {
		/* none */
	}
	for (const t of [...tmpRoots]) tmpRoots.add(t.replace(/\/$/, ""));
	tmpRoots.add("/tmp");
	tmpRoots.add("/private/tmp");
	const tmpRe = new RegExp(`(?:${[...tmpRoots].sort((a, b) => b.length - a.length).map(escapeRe).join("|")})/[^\\s"'\`/:]+`, "g");
	// schema 2 (forum mode from M4) adds request ids (R1); its tasks (K1, plan order) are deterministic and kept
	const idRe = schema2 ? /\b([TPR])(\d+)\b/g : /\b([TPA])(\d+)\b/g;
	const f = ((text: string): string => {
		let s = text;
		for (const [p, name] of pairs) s = s.split(p).join(name);
		s = s.replace(tmpRe, "<tmp>");
		// session files: <ISO time>_<uuid>.jsonl
		s = s.replace(/\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{3}Z_[0-9a-f-]{36}\.jsonl/g, "<session>.jsonl");
		// pi tool-call ids (the faux provider's tool:<ms>:<random>, real providers' call_/toolu_ ids)
		s = s.replace(/\btool:\d+:[a-z0-9]+\b/g, "<toolcall>").replace(/\b(?:call|toolu|fc)_[A-Za-z0-9]{8,}\b/g, "<toolcall>");
		// process ids
		s = s.replace(/\b(pid|PID)([ =:]+)\d+\b/g, "$1$2<pid>");
		// schema 2: SHA-256 hashes (kernel, version, system prompts) change with any kernel or prompt edit
		if (schema2) s = s.replace(/\b[0-9a-f]{64}\b/g, "<sha256>");
		// commit hashes (and git's abbreviated blob hashes): 7 to 40 lowercase hex digits
		s = s.replace(/\b[0-9a-f]{7,40}\b/g, "<sha>");
		s = s.replace(idRe, (m) => ids.get(m) ?? m);
		return s;
	}) as TextNormaliser;
	f.ids = ids;
	return f;
}

/** Numbers in a kernel-written reason string (dollars spent, seconds elapsed) become <n>; digits inside a name (worker1) stay. */
export function reasonNumbers(text: string): string {
	return text.replace(/(?<!\w)\d+(?:\.\d+)?(?!\w)/g, "<n>");
}

/** Apply f to every string inside a JSON value. */
function mapStrings(v: unknown, f: (s: string) => string): unknown {
	if (typeof v === "string") return f(v);
	if (Array.isArray(v)) return v.map((x) => mapStrings(x, f));
	if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, mapStrings(x, f)]));
	return v;
}

/** A copy of a JSON value without the named keys, at any depth. */
function dropKeys(v: unknown, keys: ReadonlySet<string>): unknown {
	if (Array.isArray(v)) return v.map((x) => dropKeys(x, keys));
	if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).filter(([k]) => !keys.has(k)).map(([k, x]) => [k, dropKeys(x, keys)]));
	return v;
}

// ---------- events ----------

/** Timestamps and durations in forum events. */
const EVENT_TIME_KEYS = new Set(["seq", "at", "openedAt", "closedAt", "assignedAt", "finishedAt"]);

const KERNEL_AGENTS = new Set(["runtime", "kernel"]);

/** The agent an event belongs to. */
export function agentOfEvent(ev: ForumEvent, owners: Map<string, string>): string {
	switch (ev.kind) {
		case "thread_opened":
		case "thread_closed":
			return ev.thread.owner;
		case "post":
			return ev.post.author;
		case "assigned":
			// the agent that assigned: the thread's owner (the authority in forum mode; the aggregator, which owns every
			// thread of the comparison modes, where the kernel's layered executor assigns)
			return owners.get(ev.assignment.thread) ?? "kernel";
		case "finished":
			// the worker's own report, or the kernel ending its assignment: either way it closes that worker's sequence
			return ev.assignment.worker;
		case "refusal":
			return KERNEL_AGENTS.has(ev.agent) ? "kernel" : ev.agent;
		case "note":
			return KERNEL_AGENTS.has(ev.agent) ? "kernel" : ev.agent;
		// EXPERIMENT ONLY (adversary.ts): never in a golden trial (the feature is off there)
		case "adversary_assigned":
			return "kernel";
		case "redteam_note":
			return ev.member;
	}
}

/** Canonical ids for every thread, post and assignment of a trace: <letter>:<owning agent>:<n>, in order of first appearance. */
export function canonicalIds(events: ForumEvent[]): Map<string, string> {
	const ids = new Map<string, string>();
	const counts = new Map<string, number>();
	const give = (id: string, owner: string) => {
		if (ids.has(id)) return;
		const letter = id[0]!;
		const key = `${letter}:${owner}`;
		const n = (counts.get(key) ?? 0) + 1;
		counts.set(key, n);
		ids.set(id, `${letter}:${owner}:${n}`);
	};
	for (const ev of events) {
		if (ev.kind === "thread_opened" || ev.kind === "thread_closed") give(ev.thread.id, ev.thread.owner);
		else if (ev.kind === "post") give(ev.post.id, ev.post.author);
		else if (ev.kind === "assigned" || ev.kind === "finished") give(ev.assignment.id, ev.assignment.worker);
	}
	return ids;
}

export function normaliseEvents(events: ForumEvent[], text: TextNormaliser): TraceEntry[] {
	const owners = new Map<string, string>();
	for (const ev of events) if (ev.kind === "thread_opened") owners.set(ev.thread.id, ev.thread.owner);
	return events.map((ev) => {
		const agent = agentOfEvent(ev, owners);
		let e = mapStrings(dropKeys(ev, EVENT_TIME_KEYS), text) as Record<string, unknown>;
		if (ev.kind === "refusal") e = { ...e, reason: reasonNumbers(e.reason as string) };
		if (ev.kind === "note" && KERNEL_AGENTS.has(ev.agent)) e = { ...e, text: reasonNumbers(e.text as string) };
		return { agent, event: e };
	});
}

// ---------- schema 2 events (forum mode from M4) ----------

/** Timestamps in schema 2 events (top level, threads, tasks, posts), and `message_seq` (a routing's reference to another event's seq). */
const EVENT2_TIME_KEYS = new Set(["seq", "at", "opened_at", "closed_at", "created_at", "started_at", "decided_at", "expires_at", "message_seq"]);

type Ev2 = Record<string, any>;

/**
 * The agent a schema 2 event belongs to: a post's author; else its actor, unless that is the kernel, when the
 * member the event is about (member_spawned, task_started, thread_joined, task_stalled) or else "kernel".
 */
export function agentOfEvent2(ev: Ev2): string {
	if (ev.kind === "post") return String(ev.post?.author ?? "kernel");
	const actor = ev.actor?.name;
	if (typeof actor === "string" && actor !== "kernel") return actor;
	if (typeof ev.member === "string") return ev.member;
	return "kernel";
}

/** Canonical ids for a schema 2 trace: threads by owner, posts by author, requests by requester (first appearance). */
export function canonicalIds2(events: readonly Ev2[]): Map<string, string> {
	const ids = new Map<string, string>();
	const counts = new Map<string, number>();
	const give = (id: unknown, owner: unknown) => {
		if (typeof id !== "string" || ids.has(id)) return;
		const key = `${id[0]}:${String(owner)}`;
		const n = (counts.get(key) ?? 0) + 1;
		counts.set(key, n);
		ids.set(id, `${key}:${n}`);
	};
	for (const ev of events) {
		if (ev.kind === "thread_opened") give(ev.thread?.id, ev.thread?.owner);
		else if (ev.kind === "post") give(ev.post?.id, ev.post?.author);
		else if (ev.kind === "request_opened") give(ev.request?.id ?? ev.request, ev.actor?.name);
	}
	return ids;
}

export function normaliseEvents2(events: readonly Ev2[], text: TextNormaliser): TraceEntry[] {
	return events.map((ev) => {
		const agent = agentOfEvent2(ev);
		let e = mapStrings(dropKeys(ev, EVENT2_TIME_KEYS), text) as Record<string, unknown>;
		// numbers in kernel-written reasons (limit stops, kernel notes) depend on spend and time
		if (ev.kind === "limit_stop") e = { ...e, reason: reasonNumbers(String(e.reason)) };
		if (ev.kind === "note" && KERNEL_AGENTS.has(String(ev.agent))) e = { ...e, text: reasonNumbers(String(e.text)) };
		return { agent, event: e };
	});
}

/**
 * summary.json schema 2 without what depends on timing or on the machine: timestamps, durations, tokens, costs, model
 * calls and wakes (how deliveries are grouped into calls; each `wait` is a call), handler times, per-agent usage and
 * the system-prompt hashes (the prompts hold scratch paths; the views keep their normalised hashes). Rule counts
 * stay, except those of the hooks raised once per model call or per tool call (`tool.call`, `tool.result`,
 * `usage.update`), which follow the number of calls (a manager's `wait` is a tool call), and of `member.resume`,
 * raised when a delivery finds the member idle rather than mid-turn.
 */
export function normaliseSummary2(summary: unknown, text: TextNormaliser): Record<string, unknown> {
	const s = structuredClone(summary) as Record<string, any>;
	for (const k of ["started_at", "ended_at", "duration_sec", "cost_usd", "tokens", "llm_calls", "manager_wakes"]) delete s[k];
	for (const a of [s.manager, ...(s.members ?? [])]) {
		if (!a) continue;
		delete a.usage;
		delete a.system_prompt_sha256;
	}
	for (const t of s.plan?.tasks ?? []) for (const k of ["created_at", "started_at", "closed_at"]) delete t[k];
	// a bash call is counted as an edit when another agent's write lands during it (shared checkout, P1 overlap)
	if (s.edits?.by_tool) delete s.edits.by_tool.bash;
	for (const r of Object.values((s.rules ?? {}) as Record<string, any>)) {
		delete r.max_handler_ms;
		for (const h of ["tool.call", "tool.result", "usage.update", "member.resume"]) delete r.by_hook?.[h];
	}
	return mapStrings(s, text) as Record<string, unknown>;
}

// ---------- summary ----------

/**
 * summary.json without its timestamps, durations, token counts and costs. In forum mode the model-call counts and
 * authority_wakes go too: how many calls an agent makes depends on how its deliveries were grouped (each wait is a
 * call, and an authority that ends its turn while a finished worker's last turn is still running is woken once more).
 */
export function normaliseSummary(summary: unknown, mode: Mode, text: TextNormaliser): Record<string, unknown> {
	const s = structuredClone(summary) as Record<string, any>;
	for (const k of ["started_at", "ended_at", "duration_sec", "cost_usd", "tokens"]) delete s[k];
	if (mode === "forum") {
		delete s.llm_calls;
		delete s.authority_wakes;
	}
	for (const a of s.agents ?? []) {
		if (!a.usage) continue;
		for (const k of ["input", "output", "cacheRead", "cacheWrite", "costUsd"]) delete a.usage[k];
		if (mode === "forum") delete a.usage.llmCalls;
	}
	const out = mapStrings(s, text) as Record<string, any>;
	if (Array.isArray(out.refusals)) out.refusals = out.refusals.map(({ at: _at, ...r }: Record<string, unknown>) => ({ ...r, reason: reasonNumbers(String(r.reason)) }));
	for (const l of out.evomas?.layers ?? []) if (l.stopped) l.stopped = reasonNumbers(l.stopped);
	return out;
}

// ---------- views ----------

export function sha256(s: string): string {
	return createHash("sha256").update(s).digest("hex");
}

function normaliseDelivered(d: Delivered, text: TextNormaliser): Delivered {
	const out = { role: d.role } as Delivered;
	if (d.tool) out.tool = d.tool;
	if (d.error) out.error = true;
	out.text = d.tool && VOLATILE_TOOLS.includes(d.tool) ? "<volatile>" : text(d.text);
	return out;
}

/**
 * A forum delivery: a digest handed to the agent as a prompt or by steering, or a wait's result. Schema 2 (forum v2)
 * adds the snapshot tools, `list_tasks`, `list_threads` and `read_thread`: their results show the forum's state at
 * the moment of the call, which the other agents change concurrently (the trace keeps every change).
 */
function isForumDelivery(d: Delivered, schema2 = false): boolean {
	if (schema2 && d.role === "tool" && ["list_tasks", "list_threads", "read_thread"].includes(d.tool ?? "")) return true;
	return (d.role === "tool" && d.tool === "wait") || (d.role === "user" && d.text.startsWith("[forum] "));
}

export function normaliseViews(calls: RawCall[], sessions: Map<string, string>, mode: Mode, text: TextNormaliser, schema2 = false): Record<string, CallView[] | ForumView> {
	const byAgent = new Map<string, RawCall[]>();
	for (const c of calls) {
		const agent = (c.session && sessions.get(c.session)) ?? `?${c.model}`;
		if (!byAgent.has(agent)) byAgent.set(agent, []);
		byAgent.get(agent)!.push(c);
	}
	const views: Record<string, CallView[] | ForumView> = {};
	for (const agent of [...byAgent.keys()].sort()) {
		const cs = byAgent.get(agent)!;
		if (mode !== "forum") {
			views[agent] = cs.map((c) => ({ system: sha256(text(c.system)), delivered: c.delivered.map((d) => normaliseDelivered(d, text)) }));
		} else {
			const systems: string[] = [];
			for (const c of cs) {
				const h = sha256(text(c.system));
				if (systems.at(-1) !== h) systems.push(h);
			}
			views[agent] = { systems, items: cs.flatMap((c) => c.delivered.filter((d) => !isForumDelivery(d, schema2)).map((d) => normaliseDelivered(d, text))) };
		}
	}
	return views;
}

// ---------- the whole capture ----------

/** session id -> agent name, from summary.json's session files (<time>_<session id>.jsonl). */
function sessionsOf(summary: Capture["summary"]): Map<string, string> {
	const m = new Map<string, string>();
	const s2 = summary as unknown as { schema_version?: number; manager?: { name: string; session_file: string | null }; members?: Array<{ name: string; session_file: string | null }> };
	const agents = s2.schema_version === 2 ? [...(s2.manager ? [s2.manager] : []), ...(s2.members ?? [])] : summary.agents;
	for (const a of agents) {
		const id = /_([0-9a-f-]{36})\.jsonl$/.exec(a.session_file ?? "")?.[1];
		if (id) m.set(id, a.name);
	}
	return m;
}

export function normalise(scenario: string, c: Capture): Golden {
	if ((c.summary as unknown as { schema_version?: number }).schema_version === 2) {
		const events = c.events as unknown as Ev2[];
		const text = textNormaliser(c.roots, canonicalIds2(events), true);
		return {
			format: GOLDEN_FORMAT,
			scenario,
			mode: c.mode,
			trace: normaliseEvents2(events, text),
			summary: normaliseSummary2(c.summary, text),
			views: normaliseViews(c.calls, sessionsOf(c.summary), c.mode, text, true),
			tree: c.tree.map(text),
		};
	}
	const text = textNormaliser(c.roots, canonicalIds(c.events));
	return {
		format: GOLDEN_FORMAT,
		scenario,
		mode: c.mode,
		trace: normaliseEvents(c.events, text),
		summary: normaliseSummary(c.summary, c.mode, text),
		views: normaliseViews(c.calls, sessionsOf(c.summary), c.mode, text),
		tree: c.tree.map(text),
	};
}
