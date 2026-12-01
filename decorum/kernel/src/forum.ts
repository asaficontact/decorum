// The forum (Forum v2, M4): threads, posts and participants, kept in memory. Threads have a type from the rulebook
// and may be linked to tasks (02 section 3.3). Posting no longer makes the author a participant: the post tool
// raises `thread.join` with cause `post` and joins only when it is allowed (H-12).
//
// The forum writes no trace itself: forum mode's forum.jsonl is the schema 2 trace (trace.ts TraceLog), and the
// tools (tools/actions.ts) emit `thread_opened`, `post`, `thread_joined` and `thread_closed` after changing the
// forum. The comparison modes use their own frozen copy (modes/legacy_trace.ts).

import type { PostKind, PostMeta, ThreadRef } from "./api.ts";
import type { TracePost, TraceThread } from "./trace.ts";

export interface Thread {
	id: string;
	/** The thread type (a rulebook `thread_types` name); never changes. */
	type: string;
	title: string;
	goal: string;
	owner: string;
	participants: string[];
	/** Linked task ids (a task has at most one thread). */
	tasks: string[];
	status: "open" | "closed";
	openedAt: string;
	closedAt?: string;
	closingSummary?: string;
}

export interface Post {
	id: string;
	thread: string;
	author: string;
	text: string;
	kind: PostKind;
	/** Agents named as @name in the text (`all` included as written). */
	mentions: string[];
	at: string;
}

export const POST_KINDS: readonly PostKind[] = ["note", "question", "answer", "objection", "approval", "decision"];

const MENTION = /(?<![\w@])@([a-z][a-z0-9-]{0,23})\b/g;

/** The @names in a post, in order, without repeats. */
export function mentionsIn(text: string): string[] {
	return [...new Set([...text.matchAll(MENTION)].map((m) => m[1]!))];
}

export class ForumError extends Error {}

export class Forum {
	private readonly threadsById = new Map<string, Thread>();
	private readonly postsByThread = new Map<string, Post[]>();
	/** Post ids each agent has been sent (delivered or queued) or has read: list_threads' "not yet sent" count. */
	private readonly sent = new Map<string, Set<string>>();
	private readonly now: () => Date;
	private nPosts = 0;

	constructor(opts: { now?: () => Date } & Record<string, unknown> = {}) {
		this.now = opts.now ?? (() => new Date());
	}

	threads(): Thread[] {
		return [...this.threadsById.values()];
	}

	has(id: string): boolean {
		return this.threadsById.has(id);
	}

	thread(id: string): Thread {
		const t = this.threadsById.get(String(id).trim().toUpperCase());
		if (!t) throw new ForumError(`No thread "${id}". Threads: ${this.threads().map((x) => x.id).join(", ") || "none yet"}.`);
		return t;
	}

	/** The event's thread reference (03 section 2.1). */
	ref(id: string): ThreadRef {
		const t = this.thread(id);
		return { id: t.id, type: t.type };
	}

	/** The id the next opened thread gets. */
	nextThreadId(): string {
		return `T${this.threadsById.size + 1}`;
	}

	posts(threadId: string): Post[] {
		return [...(this.postsByThread.get(this.thread(threadId).id) ?? [])];
	}

	/** S-10a: post metadata of a thread, oldest first (the last `max`). */
	postMeta(threadId: string, max = Infinity): PostMeta[] {
		const ps = this.postsByThread.get(threadId) ?? [];
		return ps.slice(Math.max(0, ps.length - max)).map((p) => ({ id: p.id, author: p.author, at: p.at, kind: p.kind, mentions: [...p.mentions], chars: p.text.length }));
	}

	/**
	 * Opens a thread. `owner` is its first participant. Auto-opened threads (kernel option `auto_open`) are opened
	 * with the manager as owner.
	 */
	openThread(owner: string, title: string, goal: string, opts: { readonly type?: string; readonly tasks?: readonly string[] } = {}): Thread {
		if (!title.trim()) throw new ForumError("A thread needs a title.");
		const t: Thread = {
			id: this.nextThreadId(),
			type: opts.type ?? "general",
			title: title.trim(),
			goal: goal.trim(),
			owner,
			participants: [owner],
			tasks: [...(opts.tasks ?? [])],
			status: "open",
			openedAt: this.now().toISOString(),
		};
		this.threadsById.set(t.id, t);
		this.postsByThread.set(t.id, []);
		return t;
	}

	isParticipant(threadId: string, agent: string): boolean {
		return this.thread(threadId).participants.includes(agent);
	}

	/** Adds a participant (after `thread.join` allowed). Returns false when it already was one. */
	addParticipant(threadId: string, agent: string): boolean {
		const t = this.thread(threadId);
		if (t.participants.includes(agent)) return false;
		t.participants.push(agent);
		return true;
	}

	/** Links a task to a thread. */
	linkTask(threadId: string, task: string): void {
		const t = this.thread(threadId);
		if (!t.tasks.includes(task)) t.tasks.push(task);
	}

	/** Checks a post could be written (open thread, text), without writing it. */
	checkPost(threadId: string, text: string): Thread {
		const t = this.thread(threadId);
		if (t.status === "closed") throw new ForumError(`Thread ${t.id} is closed; post in an open thread (list_threads).`);
		if (!String(text ?? "").trim()) throw new ForumError("A post needs text.");
		return t;
	}

	/** Writes a post (after `thread.post` allowed). The author does NOT become a participant (H-12). */
	post(threadId: string, author: string, text: string, kind: PostKind = "note"): Post {
		const t = this.checkPost(threadId, text);
		const p: Post = { id: `P${++this.nPosts}`, thread: t.id, author, text: text.trim(), kind, mentions: mentionsIn(text), at: this.now().toISOString() };
		this.postsByThread.get(t.id)!.push(p);
		this.markSent(author, p.id);
		return p;
	}

	closeThread(threadId: string, summary: string): Thread {
		const t = this.thread(threadId);
		if (t.status === "closed") throw new ForumError(`Thread ${t.id} is already closed.`);
		t.status = "closed";
		t.closedAt = this.now().toISOString();
		t.closingSummary = summary.trim();
		return t;
	}

	/** Records that `agent` was sent (or has read) a post. Delivery (B) calls it for each delivered or queued post. */
	markSent(agent: string, postId: string): void {
		let s = this.sent.get(agent);
		if (!s) this.sent.set(agent, (s = new Set()));
		s.add(postId);
	}

	/** How many posts of the thread the agent has not been sent (list_threads). */
	unsentCount(threadId: string, agent: string): number {
		const s = this.sent.get(agent);
		return (this.postsByThread.get(threadId) ?? []).filter((p) => !s?.has(p.id)).length;
	}

	/** $defs.thread. */
	traceThread(t: Thread): TraceThread {
		return {
			id: t.id,
			type: t.type,
			title: t.title,
			goal: t.goal,
			owner: t.owner,
			participants: [...t.participants],
			tasks: [...t.tasks],
			status: t.status,
			opened_at: t.openedAt,
			closed_at: t.closedAt ?? null,
			closing_summary: t.closingSummary ?? null,
		};
	}

	/** $defs.post. */
	tracePost(p: Post): TracePost {
		return { id: p.id, thread: p.thread, author: p.author, text: p.text, kind: p.kind, mentions: [...p.mentions], at: p.at };
	}

	// -------------------------------------------------------------------------------------------------------
	// Legacy surface (base-0). Kept only so modules other streams are rewriting in M4 still compile; nothing in
	// forum mode v2 calls it. `events` stays empty unless note/refusal are called; assignments no longer exist.
	// -------------------------------------------------------------------------------------------------------

	/** @deprecated base-0 trace rows kept in memory only (forum.jsonl is trace.ts's in forum mode v2). */
	readonly events: ForumEvent[] = [];

	/** @deprecated forum v2 has no forum-level listeners. */
	subscribe(_listener: (ev: ForumEvent) => void): () => void {
		return () => undefined;
	}

	/** @deprecated base-0 refusal row (in memory only); forum mode v2 logs decisions and limit stops through trace.ts. */
	refusal(agent: string, tool: string, rule: string, reason: string, alsoRefused: readonly string[] = []): ForumEvent {
		const ev: ForumEvent = { seq: this.events.length + 1, at: this.now().toISOString(), kind: "refusal", agent, tool, rule, reason, ...(alsoRefused.length ? { also_refused: [...alsoRefused] } : {}) };
		this.events.push(ev);
		return ev;
	}

	/** @deprecated base-0 note row (in memory only); forum mode v2 logs notes through trace.ts. */
	note(agent: string, text: string): ForumEvent {
		const ev: ForumEvent = { seq: this.events.length + 1, at: this.now().toISOString(), kind: "note", agent, text };
		this.events.push(ev);
		return ev;
	}

	/** @deprecated assignments were replaced by tasks (plan.ts). */
	assignments(): Assignment[] {
		return [];
	}

	/** @deprecated assignments were replaced by tasks (plan.ts). */
	assignmentOf(_worker: string): Assignment | undefined {
		return undefined;
	}

	/** @deprecated assignments were replaced by tasks (plan.ts). */
	assign(_threadId: string, _worker: string, _persona: string, _instructions: string): Assignment {
		throw new ForumError("assign_workers was removed in forum v2 (T-5): use submit_plan and assign_task.");
	}

	/** @deprecated assignments were replaced by tasks (plan.ts). */
	finish(_worker: string, _status: "finished" | "stopped", _summary: string, _evidence?: string): Assignment {
		throw new ForumError("finish was removed in forum v2 (T-5): use close_task.");
	}

	/** @deprecated assignments were replaced by tasks (plan.ts). */
	reopenAssignment(_worker: string): void {}
}

// ---------------------------------------------------------------------------------------------------------
// Base-0 types (schema 1), kept for modules other streams rewrite in M4 and for the comparison-mode tests.
// ---------------------------------------------------------------------------------------------------------

export type AssignmentStatus = "working" | "finished" | "stopped";

export interface Assignment {
	id: string;
	thread: string;
	worker: string;
	persona: string;
	instructions: string;
	status: AssignmentStatus;
	assignedAt: string;
	finishedAt?: string;
	summary?: string;
	evidence?: string;
}

export type ForumEvent =
	| { seq: number; at: string; kind: "thread_opened"; thread: Thread }
	| { seq: number; at: string; kind: "post"; post: Post }
	| { seq: number; at: string; kind: "assigned"; assignment: Assignment }
	| { seq: number; at: string; kind: "finished"; assignment: Assignment }
	| { seq: number; at: string; kind: "thread_closed"; thread: Thread }
	| { seq: number; at: string; kind: "refusal"; agent: string; tool: string; rule: string; reason: string; also_refused?: string[] }
	| { seq: number; at: string; kind: "note"; agent: string; text: string };

type Without<T, K extends keyof T> = T extends unknown ? Omit<T, K> : never;
export type NewForumEvent = Without<ForumEvent, "seq" | "at">;

/** One base-0 event as an agent read it in its inbox. */
export function formatEvent(ev: ForumEvent): string {
	switch (ev.kind) {
		case "post":
			return `[${ev.post.thread}] ${ev.post.author}: ${ev.post.text}`;
		case "finished":
			return `[${ev.assignment.thread}] ${ev.assignment.worker} ${ev.assignment.status === "finished" ? "finished its assignment" : "stopped without finishing"}: ${ev.assignment.summary || "(no summary)"}${ev.assignment.evidence ? `\nEvidence: ${ev.assignment.evidence}` : ""}`;
		case "thread_closed":
			return `[${ev.thread.id}] closed by ${ev.thread.owner}: ${ev.thread.closingSummary || "(no summary)"}`;
		case "thread_opened":
			return `[${ev.thread.id}] opened by ${ev.thread.owner}: ${ev.thread.title}`;
		case "assigned":
			return `[${ev.assignment.thread}] ${ev.assignment.worker} assigned`;
		case "refusal":
			return `refused ${ev.agent}'s ${ev.tool} (${ev.rule}): ${ev.reason}`;
		case "note":
			return `${ev.agent}: ${ev.text}`;
	}
}
