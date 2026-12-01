// Message delivery: who a forum event goes to, and how it reaches an agent (its inbox, pi's steering queue while it
// runs, a pending wait, a wake), including taking back steered messages pi never delivered
// (02-architecture.md section 2; moved from runtime.ts unchanged).

import type { HookName, RoutedMessage } from "./api.ts";
import type { AgentHandle } from "./agents.ts";
import { liveWorkers, workerStatusLine } from "./agents.ts";
import type { ForumEvent } from "./forum.ts";
import { revive } from "./member_loop.ts";
import { digest } from "./prompts.ts";
import type { Notification } from "./hooks.ts";
import type { Schema2Event, Schema2Kind } from "./trace.ts";
import { errorText } from "./trace.ts";
import type { ForumRuntime } from "./trial.ts";
import { isEvomas } from "./trial.ts";

export function route(rt: ForumRuntime, ev: ForumEvent): void {
	// In EvoMAS's systems the forum is only the trial's trace: agents hear from each other only through their prompts.
	if (isEvomas(rt.o.mode)) return;
	let recipients: string[] = [];
	if (ev.kind === "post") {
		// the thread's participants, plus anyone named as @name, wherever they work
		const named = ev.post.mentions.filter((m) => rt.agents.has(m));
		recipients = [...new Set([...rt.forum.thread(ev.post.thread).participants, ...named])].filter((p) => p !== ev.post.author);
	}
	else if (ev.kind === "finished") {
		const owner = rt.forum.thread(ev.assignment.thread).owner;
		if (owner !== ev.assignment.worker) recipients = [owner];
	} else if (ev.kind === "thread_closed") recipients = ev.thread.participants.filter((p) => p !== ev.thread.owner);
	for (const r of recipients) deliver(rt, r, ev);
}

export function deliver(rt: ForumRuntime, name: string, ev: ForumEvent): void {
	const a = rt.agents.get(name);
	if (!a || rt.stopped) return;
	a.inbox.push(ev);
	if (a.waiting) {
		const resolve = a.waiting;
		a.waiting = null;
		resolve(drain(rt, a));
		return;
	}
	if (a.running) {
		const evs = drain(rt, a);
		// A finished worker still in its last turn that is sent back gets its assignment reopened now, so the
		// report it files for the new work is a report, not a repeat.
		if (a.role === "worker" && a.finished && evs.some((e) => wakesFinished(rt, a, e))) {
			a.finished = false;
			a.nudges = 0;
			rt.forum.reopenAssignment(a.name);
		}
		const text = digest(evs);
		a.steered.push({ text, events: evs });
		a.session.steer(text).catch((e: unknown) => {
			a.steered = a.steered.filter((s) => s.text !== text);
			a.inbox.unshift(...evs);
			a.errors.push(`steer failed: ${errorText(e)}`);
		});
		return;
	}
	if (a.role === "authority") {
		rt.authorityWake?.();
		return;
	}
	if (a.finished && !a.loop && wakesFinished(rt, a, ev)) revive(rt, a);
}

/** A finished worker is woken only by the thread's owner or by a post that names it (@name); peers' chatter waits in its inbox. */
export function wakesFinished(rt: ForumRuntime, w: AgentHandle, ev: ForumEvent): boolean {
	if (ev.kind !== "post") return false;
	return ev.post.author === rt.forum.thread(ev.post.thread).owner || ev.post.mentions.includes(w.name);
}

export function drain(rt: ForumRuntime, a: AgentHandle): ForumEvent[] {
	return a.inbox.splice(0, a.inbox.length);
}

/**
 * A message steered after pi's last steering check of a run stays in pi's queue when the run ends. Take any such
 * messages back into the inbox, in order, so the loop that called runPrompt sees them.
 */
export function reclaimSteers(rt: ForumRuntime, a: AgentHandle): void {
	const left = a.session.clearQueue().steering;
	const back: ForumEvent[] = [];
	for (const s of a.steered) if (left.includes(s.text)) back.push(...s.events);
	a.steered = [];
	if (back.length) a.inbox.unshift(...back);
}

export function wait(rt: ForumRuntime, agent: string, timeoutSec: number, signal: AbortSignal | undefined): Promise<string> {
	const a = rt.agents.get(agent)!;
	// A message steered while this agent was busy would otherwise sit in pi's queue until wait returns.
	reclaimSteers(rt, a);
	if (a.inbox.length) return Promise.resolve(digest(drain(rt, a)));
	if (a.role === "authority" && liveWorkers(rt) === 0) return Promise.resolve("No worker is working, so no message will arrive. Continue, or finish.");
	if (rt.stopped) return Promise.resolve(`The trial is stopping: ${rt.stopReason}`);
	return new Promise((resolve) => {
		const done = (out: string) => {
			rt.scheduler.clearTimeout(timer);
			a.waiting = null;
			signal?.removeEventListener("abort", onAbort);
			rt.abort.signal.removeEventListener("abort", onAbort);
			resolve(out);
		};
		const onAbort = () => done(`Stopped while waiting${rt.stopped ? `: ${rt.stopReason}` : "."}`);
		const timer = rt.scheduler.setTimeout(() => done(`No forum message in ${timeoutSec} s. ${workerStatusLine(rt)}`), timeoutSec * 1000);
		a.waiting = (evs) => done(evs.length ? digest(evs) : `Every worker has stopped. ${workerStatusLine(rt)}`);
		signal?.addEventListener("abort", onAbort, { once: true });
		rt.abort.signal.addEventListener("abort", onAbort, { once: true });
	});
}

// =========================================================================================================
// Forum v2 delivery (M4 S0 stubs; stream B implements; F-23..F-30, 03 section 3.4-3.5). The functions above are
// today's (base-0) delivery and go away when forum mode switches over.
// =========================================================================================================

/** One item in an agent's v2 inbox: a trace event as one digest line (04 section 1.5, digest.md.j2 `lines`). */
export interface InboxItem {
	/** The trace `seq` of the event the line is about. */
	readonly seq: number;
	readonly kind: Schema2Kind;
	readonly line: string;
	/** The event itself, for tests and for routing decisions. */
	readonly event: Schema2Event;
}

/**
 * H-16: route one routable message (post, task_* , thread_closed): compute the default recipients (F-25..F-27),
 * raise `message.route` (never for requests, decisions or notifications, F-28), log `routing` when the final split
 * differs from the default, probe `thread.read` for non-participants (F-29), then deliverTo/queueTo each.
 */
export function routeMessage(_rt: ForumRuntime, _msg: RoutedMessage, _event: Schema2Event): void {
	throw new Error("not implemented (stream B)");
}

/** Deliver and wake: inbox, then pi's steering queue if running, a pending wait, or a wake. Held for an unspawned member. */
export function deliverTo(_rt: ForumRuntime, _name: string, _item: InboxItem): void {
	throw new Error("not implemented (stream B)");
}

/** Queue without waking: the item waits in the inbox until the agent's next wake. */
export function queueTo(_rt: ForumRuntime, _name: string, _item: InboxItem): void {
	throw new Error("not implemented (stream B)");
}

/**
 * A rule's notification (F-4, F-23..F-24b): apply the per (rule, recipient) caps (NOTIFY_MIN_GAP_SEC,
 * NOTIFY_MAX_PER_TRIAL), replace an undelivered one from the same rule (F-24), log a `notification` event
 * (`dropped`/`queued`), count drops in rt.stats, and deliver (or queue when raised from tool.result/usage.update).
 */
export function notify(_rt: ForumRuntime, _n: Notification, _from: { readonly hook: HookName; readonly value: unknown }): void {
	throw new Error("not implemented (stream B)");
}
