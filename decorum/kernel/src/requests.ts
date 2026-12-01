// Requests: what a `defer` opens (F-14..F-22, 03 section 3.3; W4.6). The hook bus opens one when a real raise
// resolves to defer (hooks.ts record); the manager decides it with `decide`; on approval the kernel re-raises the hook
// with `approved: {by, request}` acting as the requester (F-19) and, if the rules now allow it, performs the action
// through the handlers the raising tool attached; a pending request expires after `request.timeout_sec` (on the
// injected scheduler) and every pending one at trial end (F-21).
//
// Trace order (fixture trial-decisions): `decision` (defer, request R1) -> `request_opened`; on approval the
// action's own events (e.g. `plan_amended`) -> `request_closed`. The approver is told of a new request and the
// requester of the outcome by delivery (deliver: not routable, F-28).

import type { Actor, HookName, IsoTime, RequestView } from "./api.ts";
import type { Outcome } from "./hooks.ts";
import { digestLine } from "./prompts.ts";
import type { TimerHandle } from "./scheduler.ts";
import type { NewSchema2Event, RequestState, Schema2Event } from "./trace.ts";

export interface RequestRecord {
	/** `R1`, `R2`, ... */
	id: string;
	hook: HookName;
	requester: string;
	approver: string;
	/** The deferring rule's key. */
	rule: string;
	question: string | null;
	state: RequestState;
	opened_at: IsoTime;
	closed_at: IsoTime | null;
	note: string | null;
	task: string | null;
	thread: string | null;
	/** The deferred event's thread type (R-5), or null. */
	thread_type: string | null;
	/** The deferred event's actor (the requester). */
	actor: Actor;
	/** The deferred event's own fields (without hook, seq, at, approved, actor, thread, task), re-raised on approval (F-19). */
	fields: unknown;
	/** Where the deferred action was taken: its tool and call id (the re-raise's decision row reuses them). */
	at: { readonly agent: string; readonly tool: string; readonly toolCallId: string | null };
}

/**
 * What the raising tool (stream C) does when its deferred action is decided. Attached through `RecordAt.request`
 * (hooks.ts) or `Requests.attach`.
 */
export interface RequestHandlers {
	/** F-19: the approved re-raise allowed the action; perform it as the requester. A throw closes the request as approved_then_refused. */
	perform?(outcome: Outcome): void;
	/** Any other close (rejected, expired, approved_then_refused), with the line the requester is told (F-22 uses it). */
	settled?(state: Exclude<RequestState, "pending" | "approved">, line: string): void;
}

/** What the requests need from the trial (hooks.ts forumHookHost binds the kernel's; tests bind their own). */
export interface RequestsHost {
	readonly manager: string;
	now(): number;
	/** The kernel option `request.timeout_sec` (default 600). */
	timeoutSec(): number;
	setTimeout(fn: () => void, ms: number): TimerHandle;
	clearTimeout(handle: TimerHandle): void;
	emit(ev: NewSchema2Event): Schema2Event;
	/** Deliver (and wake) an agent with one digest line about this event (delivery.ts deliverTo). */
	tell(agent: string, ev: Schema2Event, line: string): void;
	/** F-19: re-raise the request's hook with `approved` set, as the requester; returns the recorded outcome. */
	reraise(r: RequestRecord): Outcome;
}

/** A `decide` call the kernel cannot carry out (unknown request, wrong approver): the tool's error text. */
export class RequestError extends Error {}

/** F-15: what the requester's tool call returns at once. */
export function requestSentText(id: string, approver: string): string {
	return `Request ${id} sent to ${approver} for approval; you will be told the answer.`;
}

/** The action a request asks for, in words (`[R1] m2 asks to <action>`, 04 section 1.5). */
export function requestAction(hook: HookName, r: { readonly task: string | null; readonly thread: string | null; readonly fields: unknown }): string {
	const f = (r.fields ?? {}) as Record<string, unknown>;
	switch (hook) {
		case "plan.amend": {
			const c = (f.change ?? {}) as { kind?: string; task?: unknown; member?: { name?: string } };
			if (c.kind === "add_task") return `add task "${(c.task as { title?: string } | undefined)?.title ?? "?"}"`;
			if (c.kind === "add_member") return `add member ${c.member?.name ?? "?"}`;
			return `${(c.kind ?? "change").replace("_task", "")} task ${typeof c.task === "string" ? c.task : "?"}`;
		}
		case "task.assign":
			return f.claim === true ? `claim ${r.task}` : `assign ${r.task} to ${String(f.assignee)}`;
		case "task.close":
			return `close ${r.task}`;
		case "thread.create":
			return `open a ${String(f.type)} thread "${String(f.title)}"`;
		case "thread.join":
			return `join ${r.thread}`;
		default:
			return hook;
	}
}

export class Requests {
	readonly all = new Map<string, RequestRecord>();
	private host: RequestsHost | null = null;
	private readonly handlers = new Map<string, RequestHandlers>();
	private readonly timers = new Map<string, TimerHandle>();
	private reserved = 0;

	/** Connects the requests to the trial (hooks.ts forumHookHost does it when the bus is built). */
	bind(host: RequestsHost): void {
		this.host = host;
	}

	private h(): RequestsHost {
		if (this.host === null) throw new Error("requests: not bound to a trial (Requests.bind)");
		return this.host;
	}

	/** The id the next request gets (`R1`, `R2`, ...); reserved, so the decision event can name it before `open`. */
	nextId(): string {
		return `R${++this.reserved}`;
	}

	/**
	 * Open a request for a deferred action (F-15): logs `request_opened`, tells the approver (a delivery that wakes
	 * it) and schedules the expiry (F-21). `id` is one `nextId` reserved, or a new one.
	 */
	open(r: Omit<RequestRecord, "id" | "state" | "closed_at" | "note"> & { readonly id?: string }, handlers?: RequestHandlers): RequestRecord {
		const host = this.h();
		const rec: RequestRecord = { ...r, id: r.id ?? this.nextId(), state: "pending", closed_at: null, note: null };
		this.all.set(rec.id, rec);
		if (handlers !== undefined) this.handlers.set(rec.id, handlers);
		const ev = host.emit({
			kind: "request_opened",
			actor: rec.actor,
			task: rec.task,
			thread: rec.thread,
			thread_type: rec.thread_type,
			request: rec.id,
			state: "pending",
			note: null,
			hook: rec.hook,
			requester: rec.requester,
			approver: rec.approver,
			rule: rec.rule,
			question: rec.question,
		});
		const action = `${requestAction(rec.hook, rec)}${rec.question === null ? "" : ` (${rec.question})`}`;
		host.tell(rec.approver, ev, digestLine.request(rec.id, rec.requester, action, rec.rule));
		this.timers.set(rec.id, host.setTimeout(() => this.close(rec, "expired", null, null), host.timeoutSec() * 1000));
		return rec;
	}

	/** Attach (or replace) what happens when request `id` is decided. */
	attach(id: string, handlers: RequestHandlers): void {
		if (!this.all.has(id)) throw new RequestError(`No request ${id}.`);
		this.handlers.set(id, handlers);
	}

	/**
	 * The manager's `decide` tool (F-18..F-20): approve (re-raise as the requester, then perform) or reject; logs
	 * `request_closed` and tells the requester. Returns the tool result text; throws RequestError for an unknown
	 * request or a caller that is not its approver.
	 */
	decide(id: string, decision: "approve" | "reject", by: string, note: string | null): string {
		const host = this.h();
		const r = this.all.get(id);
		if (r === undefined) {
			const pending = this.pending().map((p) => p.id);
			throw new RequestError(`No request ${id}.${pending.length ? ` Pending: ${pending.join(", ")}.` : " No request is pending."}`);
		}
		if (by !== r.approver) throw new RequestError(`Request ${id} is for ${r.approver} to decide, not ${by}.`);
		if (r.state !== "pending") return `Request ${id} is already closed (${r.state}).`;
		const actor: Actor = { name: by, role: by === host.manager ? "manager" : "member" };
		if (decision === "reject") {
			this.close(r, "rejected", note, actor);
			return `Rejected ${id}.`;
		}
		const outcome = host.reraise(r);
		if (outcome.effect === "refuse") {
			this.close(r, "approved_then_refused", note, actor, outcome.reason ?? "");
			return `Approved ${id}, but the rules now refuse it (${outcome.rule}): ${outcome.reason}`;
		}
		try {
			this.handlers.get(id)?.perform?.(outcome);
		} catch (e) {
			const reason = e instanceof Error ? e.message : String(e);
			this.close(r, "approved_then_refused", note, actor, reason);
			return `Approved ${id}, but it could not be carried out: ${reason}`;
		}
		this.close(r, "approved", note, actor);
		return `Approved ${id}; done.`;
	}

	/**
	 * Expire every pending request whose `request.timeout_sec` has passed at `now`, or all of them (`all`: trial end,
	 * F-21). The scheduler expires each on time by itself; this is for trial end and for a caller that polls.
	 */
	expire(now: IsoTime, all = false): RequestRecord[] {
		const host = this.h();
		const nowMs = Date.parse(now);
		const out: RequestRecord[] = [];
		for (const r of this.all.values()) {
			if (r.state !== "pending") continue;
			if (all || Date.parse(r.opened_at) + host.timeoutSec() * 1000 <= nowMs) {
				this.close(r, "expired", null, null);
				out.push(r);
			}
		}
		return out;
	}

	/** Pending requests for the state view (S-8), in id order. Empty (not an error) before the requests are bound. */
	pending(): RequestView[] {
		return [...this.all.values()].filter((r) => r.state === "pending").map((r) => ({ id: r.id, hook: r.hook, requester: r.requester, approver: r.approver, rule: r.rule, opened_at: r.opened_at }));
	}

	/** summary.json `requests`. */
	counts(): { opened: number; approved: number; rejected: number; expired: number; approved_then_refused: number } {
		const c = { opened: this.all.size, approved: 0, rejected: 0, expired: 0, approved_then_refused: 0 };
		for (const r of this.all.values()) if (r.state !== "pending") c[r.state]++;
		return c;
	}

	/** Closes a request: logs `request_closed` (actor: the decider, or `kernel` for an expiry), tells the parties. */
	private close(r: RequestRecord, state: Exclude<RequestState, "pending">, note: string | null, actor: Actor | null, reason = ""): void {
		if (r.state !== "pending") return;
		const host = this.h();
		const timer = this.timers.get(r.id);
		if (timer !== undefined) {
			host.clearTimeout(timer);
			this.timers.delete(r.id);
		}
		r.state = state;
		r.note = note;
		r.closed_at = new Date(host.now()).toISOString();
		const ev = host.emit({
			kind: "request_closed",
			actor: actor ?? { name: "kernel", role: "kernel" },
			task: r.task,
			thread: r.thread,
			thread_type: r.thread_type,
			request: r.id,
			state,
			note,
		});
		const line =
			state === "approved" ? digestLine.requestApproved(r.id, r.approver)
			: state === "rejected" ? digestLine.requestRejected(r.id, note)
			: state === "expired" ? digestLine.requestExpired(r.id)
			: digestLine.requestApprovedThenRefused(r.id, reason);
		host.tell(r.requester, ev, line);
		// F-21: both parties are told of an expiry; the approver learns the other outcomes from its decide call.
		if (state === "expired" && r.approver !== r.requester) host.tell(r.approver, ev, line);
		const handlers = this.handlers.get(r.id);
		this.handlers.delete(r.id);
		if (state !== "approved") handlers?.settled?.(state, line);
	}
}
