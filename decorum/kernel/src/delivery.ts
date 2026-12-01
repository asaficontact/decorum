// Message delivery: who a forum event goes to, and how it reaches an agent (its inbox, pi's steering queue while it
// runs, a pending wait, a wake), including taking back steered messages pi never delivered
// (02-architecture.md section 2; moved from runtime.ts unchanged).

import type { Actor, RoutedMessage, Routing } from "./api.ts";
import type { AgentHandle } from "./agents.ts";
import { liveWorkers, workerStatusLine } from "./agents.ts";
import { LEGACY_THREAD_TYPE, MANAGER, NOTIFY_MAX_PER_TRIAL, NOTIFY_MIN_GAP_SEC } from "./constants.ts";
import type { ForumEvent } from "./forum.ts";
import type { Notification, NotifyFrom } from "./hooks.ts";
import { actionFieldsOf, actorOf, addRuleTextChars, KERNEL_ACTOR, threadRef } from "./hooks.ts";
import { revive } from "./member_loop.ts";
import { digest, renderDigest } from "./prompts.ts";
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
// Forum v2 delivery (M4 W4.5, W4.7, quiescence; F-23..F-30, 03 sections 3.4-3.5). The functions above are today's
// (base-0) delivery and go away when forum mode switches over (stream C).
//
// Each agent has a v2 mailbox kept here (per runtime): its inbox items, the `wait` call waiting on it, and the
// texts handed to pi's steering queue. `deliverTo` puts an item in the inbox and wakes the agent: it returns the
// agent's `wait`, steers it if it is mid-turn, or calls the waker its loop registered (`setWaker`: the manager's
// loop; a member's resume, which raises member.resume; stream C). An unspawned member's items are held until it
// spawns (its loop drains them). `queueTo` puts an item in the inbox without waking.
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

interface Mailbox {
	items: InboxItem[];
	/** Set while the agent is inside `wait`: returns its wait with whatever the inbox holds. */
	waiter: (() => void) | null;
	/** Texts handed to pi's steering queue in the current run, with their items (taken back if pi never delivered them). */
	steered: Array<{ readonly text: string; readonly items: readonly InboxItem[] }>;
}

interface DeliveryState {
	readonly boxes: Map<string, Mailbox>;
	readonly wakers: Map<string, (cause: Schema2Kind) => void>;
	/** F-23: per `rule\0recipient`, the trial time of the last notification sent and how many were sent. */
	readonly caps: Map<string, { last: number; count: number }>;
	/** The waiting set the last quiescence wake was for, or null when a member has worked since (once per episode). */
	quiescentKey: string | null;
}

const deliveryStates = new WeakMap<object, DeliveryState>();

function dstate(rt: ForumRuntime): DeliveryState {
	let st = deliveryStates.get(rt);
	if (st === undefined) deliveryStates.set(rt, (st = { boxes: new Map(), wakers: new Map(), caps: new Map(), quiescentKey: null }));
	return st;
}

function box(rt: ForumRuntime, name: string): Mailbox {
	const st = dstate(rt);
	let mb = st.boxes.get(name);
	if (mb === undefined) st.boxes.set(name, (mb = { items: [], waiter: null, steered: [] }));
	return mb;
}

/** An agent the kernel can deliver to: the manager or a member (any state, unspawned included). */
export function isKnownAgent(rt: ForumRuntime, name: string): boolean {
	return name === MANAGER || rt.members.has(name);
}

/** The items in an agent's inbox, oldest first (not removed). */
export function inboxOf(rt: ForumRuntime, name: string): readonly InboxItem[] {
	return box(rt, name).items;
}

/** Removes and returns an agent's inbox, oldest first (taking back first what pi's steering queue never delivered). */
export function takeInbox(rt: ForumRuntime, name: string): InboxItem[] {
	reclaimSteered(rt, name);
	const mb = box(rt, name);
	return mb.items.splice(0, mb.items.length);
}

/** Registers (or with null, removes) how an agent that is neither in `wait` nor mid-turn is woken (stream C). */
export function setWaker(rt: ForumRuntime, name: string, waker: ((cause: Schema2Kind) => void) | null): void {
	const st = dstate(rt);
	if (waker === null) st.wakers.delete(name);
	else st.wakers.set(name, waker);
}

/**
 * A message steered after pi's last steering check of a run stays in pi's queue when the run ends. Takes any such
 * items back into the inbox, in order, so the loop that called runPrompt sees them. Call it after each run.
 */
export function reclaimSteered(rt: ForumRuntime, name: string): void {
	const mb = box(rt, name);
	if (mb.steered.length === 0) return;
	const a = rt.agents.get(name);
	const left = a === undefined ? [] : a.session.clearQueue().steering;
	const back: InboxItem[] = [];
	for (const s of mb.steered) if (left.includes(s.text)) back.push(...s.items);
	mb.steered = [];
	if (back.length) mb.items.unshift(...back);
}

/** The digest of some inbox items (digest.md.j2). */
export function renderInbox(items: readonly InboxItem[], status: string | null): string {
	const lines = items.map((i) => i.line);
	try {
		return renderDigest({ lines, status });
	} catch (e) {
		// Until stream E's renderer lands: the same text as digest.md.j2.
		if (!(e instanceof Error) || !e.message.startsWith("not implemented")) throw e;
		const head = `[forum] ${lines.length === 1 ? "New message" : `${lines.length} new messages`}:`;
		return [head, ...lines].join("\n") + (status ? `\n\n${status}` : "");
	}
}

/** The member status line (wait timeouts, the manager's digests): each member's state and current task. */
export function memberStatusLine(rt: ForumRuntime): string {
	const parts = [...rt.members.values()].map((m) =>
		m.state === "working" || m.state === "waiting" ? `${m.name} ${m.state}${m.current_task ? ` on ${m.current_task}` : ""}` : m.state === "unspawned" ? `${m.name} not spawned` : `${m.name} ${m.state}`,
	);
	return parts.length === 0 ? "No members yet." : `Members: ${parts.join("; ")}.`;
}

/** A thread as delivery and the state view read it from the forum (stream C's records; read defensively). */
export interface ThreadInfo {
	readonly id: string;
	readonly type: string;
	readonly title: string;
	readonly goal: string;
	readonly owner: string;
	readonly participants: readonly string[];
	readonly tasks: readonly string[];
	readonly status: "open" | "closed";
	readonly opened_at: string;
}

/** The thread `id` of the trial's forum, or null when there is none. */
export function threadInfo(rt: ForumRuntime, id: string): ThreadInfo | null {
	let t: Record<string, unknown> | undefined;
	try {
		t = rt.forum.thread(id) as unknown as Record<string, unknown> | undefined;
	} catch {
		return null;
	}
	if (t === undefined || t === null) return null;
	const list = (x: unknown): string[] => (Array.isArray(x) ? x.map(String) : []);
	return {
		id: String(t.id),
		type: typeof t.type === "string" ? t.type : LEGACY_THREAD_TYPE,
		title: String(t.title ?? ""),
		goal: String(t.goal ?? ""),
		owner: String(t.owner ?? MANAGER),
		participants: list(t.participants),
		tasks: list(t.tasks),
		status: t.status === "closed" ? "closed" : "open",
		opened_at: String(t.opened_at ?? t.openedAt ?? ""),
	};
}

/** The digest line of an event for one recipient (04 section 1.5). */
export function digestLine(ev: Schema2Event, recipient: string): string {
	switch (ev.kind) {
		case "post":
			return `[${ev.post.thread}] ${ev.post.author}: ${ev.post.text}`;
		case "task_assigned":
			if (ev.claim) return `[${ev.task}] claimed by ${ev.assignee}`;
			return `[${ev.task}] assigned to ${ev.assignee === recipient ? "you" : ev.assignee} by ${ev.actor?.name ?? MANAGER}`;
		case "task_closed":
			return `[${ev.task}] closed by ${ev.by}: ${ev.summary}${ev.evidence ? `\nEvidence: ${ev.evidence}` : ""}`;
		case "task_stalled":
			return `[${ev.task}] ${ev.member} stopped without closing it: ${ev.last_text}`;
		case "task_reopened":
			return `[${ev.task}] reopened by ${ev.by}: ${ev.reason}`;
		case "task_cancelled":
			return `[${ev.task}] cancelled by ${ev.by}: ${ev.reason}`;
		case "thread_closed":
			return `[${ev.thread.id}] closed by ${ev.actor?.name ?? MANAGER}: ${ev.thread.closing_summary ?? ""}`;
		case "notification":
			return `[rule ${ev.rule}] ${ev.text}`;
		case "note":
			return `[note] ${ev.agent}: ${ev.text}`;
		default:
			return `[${ev.kind}]`;
	}
}

/** F-29: what a recipient that may not read the thread receives instead of the post. */
export function unreadableNotice(thread: string): string {
	return `You were mentioned in ${thread}, which you may not read.`;
}

/**
 * F-25: the default routing of a routable message. A post: every participant of its thread plus every mentioned agent
 * (`@all`: every participant), minus the author; delivered to the manager, a working or waiting member, a mentioned
 * agent, or anyone when the author is the thread's owner or the manager; queued for any other member (idle,
 * stopped, unspawned). A task closing: the manager (and the owner, when someone else closed it). A stall: the
 * manager. An assignment: the assignee and the previous owner (a claim: the manager). A reopen: the owner and
 * collaborators and the owners of tasks that depend on it. A cancel: the owner and collaborators. A thread closing:
 * every participant except the closer. Task and thread messages are all delivered.
 */
export function defaultRouting(rt: ForumRuntime, msg: RoutedMessage, ev: Schema2Event): Routing {
	const deliver: string[] = [];
	const queue: string[] = [];
	if (msg.kind === "post") {
		const info = threadInfo(rt, msg.thread);
		const participants = info?.participants ?? [];
		const author = msg.post.author;
		const mentions = msg.post.mentions;
		const all = mentions.includes("all");
		const authorWakes = author === MANAGER || (info !== null && author === info.owner);
		for (const r of new Set([...participants, ...mentions.filter((m) => m !== "all")])) {
			if (r === author) continue;
			const state = rt.members.get(r)?.state;
			const mentioned = all || mentions.includes(r);
			if (r === MANAGER || state === "working" || state === "waiting" || mentioned || authorWakes) deliver.push(r);
			else queue.push(r);
		}
		return { deliver, queue };
	}
	if (msg.kind === "thread_closed") {
		const info = threadInfo(rt, msg.thread);
		const participants = info?.participants ?? (ev.kind === "thread_closed" ? ev.thread.participants : []);
		return { deliver: participants.filter((p) => p !== msg.by), queue };
	}
	const task = taskOf(rt, msg.task);
	const people = (list: ReadonlyArray<string | null | undefined>) => [...new Set(list.filter((x): x is string => typeof x === "string" && x !== msg.by))];
	switch (msg.kind) {
		case "task_closed":
			return { deliver: people([MANAGER, task?.owner]), queue };
		case "task_stalled":
			return { deliver: people([MANAGER]), queue };
		case "task_assigned": {
			if (ev.kind === "task_assigned") return { deliver: people(ev.claim ? [MANAGER] : [ev.assignee, ev.previous_owner]), queue };
			return { deliver: people([task?.owner]), queue };
		}
		case "task_reopened": {
			const dependents = task === null ? [] : [...rt.plan.tasks.values()].filter((t) => t.depends_on.includes(task.id)).map((t) => t.owner);
			return { deliver: people([task?.owner, ...(task?.collaborators ?? []), ...dependents]), queue };
		}
		case "task_cancelled":
			return { deliver: people([task?.owner, ...(task?.collaborators ?? [])]), queue };
	}
	return { deliver, queue };
}

function taskOf(rt: ForumRuntime, id: string): { readonly id: string; readonly owner: string | null; readonly collaborators: readonly string[] } | null {
	try {
		return rt.plan.tasks.get(id) ?? null;
	} catch {
		return null;
	}
}

/**
 * H-16: route one routable message (post, task_*, thread_closed): compute the default recipients (F-25), raise
 * `message.route` (never for requests, decisions or notifications, F-28; `routing` logged by the bus when a rule
 * changed it), then deliverTo / queueTo each recipient. F-29: a recipient that is not a participant of the post's
 * thread is probed with `thread.read`; if refused it receives the fixed notice, not the post.
 */
export function routeMessage(rt: ForumRuntime, msg: RoutedMessage, event: Schema2Event): void {
	if (rt.stopped) return;
	const info = msg.thread === null ? null : threadInfo(rt, msg.thread);
	const by = msg.kind === "post" ? msg.post.author : msg.by;
	const actor: Actor = (event as { actor?: Actor }).actor ?? (by === "kernel" ? KERNEL_ACTOR : actorOf(by));
	const task = msg.kind === "post" ? ((event as { task?: string | null }).task ?? null) : msg.kind === "thread_closed" ? null : msg.task;
	const fields = { actor, thread: info === null ? null : threadRef(info.id, info.type), task };
	const routing = rt.bus().route(msg, fields, defaultRouting(rt, msg, event), (n) => isKnownAgent(rt, n));
	const send = (name: string, wake: boolean) => {
		let item: InboxItem = { seq: event.seq, kind: event.kind, line: digestLine(event, name), event };
		if (msg.kind === "post" && info !== null && !info.participants.includes(name)) {
			const read = rt.bus().probe("thread.read", { actor: actorOf(name), thread: threadRef(info.id, info.type), task: null });
			if (read.effect === "refuse" && event.kind === "post") item = { ...item, line: unreadableNotice(info.id), event: { ...event, post: { ...event.post, text: "" } } };
		}
		if (wake) deliverTo(rt, name, item);
		else queueTo(rt, name, item);
	};
	for (const name of routing.deliver) send(name, true);
	for (const name of routing.queue) send(name, false);
}

/** F-24: a notification from a rule that already has one undelivered in this inbox replaces it. True when replaced. */
function replaceNotification(mb: Mailbox, item: InboxItem): boolean {
	if (item.event.kind !== "notification") return false;
	const rule = item.event.rule;
	const i = mb.items.findIndex((x) => x.event.kind === "notification" && x.event.rule === rule);
	if (i < 0) return false;
	mb.items[i] = item;
	return true;
}

/**
 * Deliver and wake (F-26): the inbox, then the agent's `wait` if it is in one, else pi's steering queue if it is
 * mid-turn, else its waker (the manager's loop; a member's resume, subject to member.resume). Held for an
 * unspawned member (it reads the items when it spawns). A notification that replaces an undelivered one does not
 * wake again (F-24). Nothing is delivered once the trial is stopping.
 */
export function deliverTo(rt: ForumRuntime, name: string, item: InboxItem): void {
	if (rt.stopped) return;
	const st = dstate(rt);
	const mb = box(rt, name);
	if (name !== MANAGER) st.quiescentKey = null;
	if (replaceNotification(mb, item)) return;
	mb.items.push(item);
	if (mb.waiter !== null) {
		const w = mb.waiter;
		mb.waiter = null;
		w();
		return;
	}
	if (rt.members.get(name)?.state === "unspawned") return;
	const a = rt.agents.get(name);
	if (a !== undefined && a.running) {
		const items = mb.items.splice(0, mb.items.length);
		const text = renderInbox(items, null);
		mb.steered.push({ text, items });
		a.session.steer(text).catch((e: unknown) => {
			mb.steered = mb.steered.filter((s) => s.text !== text);
			mb.items.unshift(...items);
			a.errors.push(`steer failed: ${errorText(e)}`);
		});
		return;
	}
	const waker = st.wakers.get(name);
	if (waker !== undefined) waker(item.kind);
	else if (name === MANAGER) rt.authorityWake?.();
}

/** Queue without waking (F-26): the item waits in the inbox until the agent's next wake. */
export function queueTo(rt: ForumRuntime, name: string, item: InboxItem): void {
	if (rt.stopped) return;
	const mb = box(rt, name);
	if (replaceNotification(mb, item)) return;
	mb.items.push(item);
}

/**
 * A rule's notification (F-4, F-23..F-24b): per (rule, recipient) at most one per NOTIFY_MIN_GAP_SEC of trial time
 * and NOTIFY_MAX_PER_TRIAL per trial. One `notification` event per notify effect: `recipients` are the agents it
 * reached; when every named agent was over a cap it is logged `dropped: true` (with every named agent) and counted
 * in `notifications_dropped`. From `tool.result` and `usage.update` it is queued (`queued: true`) and never wakes
 * (F-24a); from any other hook it is delivered. Unknown agents receive nothing. Returns the event.
 */
export function notify(rt: ForumRuntime, n: Notification, from: NotifyFrom): Schema2Event {
	const st = dstate(rt);
	const now = rt.o.now();
	const named = [...new Set(n.agents)];
	const capKey = (r: string) => `${n.rule}\u0000${r}`;
	const reached = named.filter((r) => {
		const c = st.caps.get(capKey(r));
		return c === undefined || (c.count < NOTIFY_MAX_PER_TRIAL && now - c.last >= NOTIFY_MIN_GAP_SEC * 1000);
	});
	const dropped = reached.length === 0 && named.length > 0;
	const queued = from.hook === "tool.result" || from.hook === "usage.update";
	const fields = from.event === undefined ? { actor: KERNEL_ACTOR, task: null, thread: null, thread_type: null } : actionFieldsOf(from.event);
	const ev = rt.trace.emit({
		kind: "notification",
		...fields,
		rule: n.rule,
		value: n.value,
		hook: from.hook,
		effect: "notify",
		member: fields.actor.role === "kernel" ? null : fields.actor.name,
		reason: n.text,
		recipients: dropped ? named : reached,
		text: n.text,
		text_chars: n.text.length,
		queued,
		dropped,
	});
	if (dropped) {
		rt.stats.notifications_dropped++;
		return ev;
	}
	for (const r of reached) {
		const c = st.caps.get(capKey(r));
		st.caps.set(capKey(r), { last: now, count: (c?.count ?? 0) + 1 });
		if (!isKnownAgent(rt, r)) continue;
		addRuleTextChars(rt, r, n.text.length);
		const item: InboxItem = { seq: ev.seq, kind: "notification", line: digestLine(ev, r), event: ev };
		if (queued) queueTo(rt, r, item);
		else deliverTo(rt, r, item);
	}
	return ev;
}

/** F-30: whether `agent` may read thread `id` (a `thread.read` probe as that agent). */
export function canRead(rt: ForumRuntime, agent: string, id: string): boolean {
	const info = threadInfo(rt, id);
	if (info === null) return false;
	return rt.bus().probe("thread.read", { actor: actorOf(agent), thread: threadRef(info.id, info.type), task: null }).effect !== "refuse";
}

/**
 * F-30 for `list_threads`: each thread with whether the caller may read it. The tool shows a thread the caller may
 * not read with its id, type and status only.
 */
export function threadsForList(rt: ForumRuntime, agent: string): Array<{ readonly thread: ThreadInfo; readonly readable: boolean }> {
	return rt.forum.threads().flatMap((t) => {
		const info = threadInfo(rt, t.id);
		return info === null ? [] : [{ thread: info, readable: canRead(rt, agent, info.id) }];
	});
}

/**
 * The v2 `wait` tool (04 section 1.2): returns the inbox at once if it holds anything; for the manager, returns at
 * once when no member has a task in progress (no message can come); otherwise waits for a delivery or the timeout
 * (on the scheduler). A working member is `waiting` while inside it. Entering it checks quiescence, so the manager's
 * wait returns once every live member waits too (N-4).
 */
export function waitFor(rt: ForumRuntime, agent: string, timeoutSec: number, signal: AbortSignal | undefined): Promise<string> {
	reclaimSteered(rt, agent);
	const mb = box(rt, agent);
	const status = agent === MANAGER ? memberStatusLine(rt) : null;
	if (mb.items.length) return Promise.resolve(renderInbox(mb.items.splice(0, mb.items.length), status));
	if (rt.stopped) return Promise.resolve(`The trial is stopping: ${rt.stopReason}`);
	if (agent === MANAGER && [...rt.members.values()].every((m) => m.current_task === null && m.state !== "working" && m.state !== "waiting"))
		return Promise.resolve(`No member has a task in progress, so no message will arrive. Continue, or end your turn. ${memberStatusLine(rt)}`);
	return new Promise((resolve) => {
		const rec = rt.members.get(agent);
		const wasWorking = rec !== undefined && rec.state === "working";
		if (wasWorking) rec.state = "waiting";
		const done = (out: string) => {
			rt.scheduler.clearTimeout(timer);
			mb.waiter = null;
			signal?.removeEventListener("abort", onAbort);
			rt.abort.signal.removeEventListener("abort", onAbort);
			if (wasWorking && rec.state === "waiting") rec.state = "working";
			resolve(out);
		};
		const onAbort = () => done(`Stopped while waiting${rt.stopped ? `: ${rt.stopReason}` : "."}`);
		const timer = rt.scheduler.setTimeout(() => done(`No forum message in ${timeoutSec} s. ${memberStatusLine(rt)}`), timeoutSec * 1000);
		mb.waiter = () => {
			if (agent !== MANAGER) dstate(rt).quiescentKey = null;
			done(renderInbox(mb.items.splice(0, mb.items.length), agent === MANAGER ? memberStatusLine(rt) : null));
		};
		signal?.addEventListener("abort", onAbort, { once: true });
		rt.abort.signal.addEventListener("abort", onAbort, { once: true });
		checkQuiescence(rt);
	});
}

/** Whether `agent` is inside `wait` now. */
export function isWaiting(rt: ForumRuntime, agent: string): boolean {
	return box(rt, agent).waiter !== null;
}

/**
 * Quiescence (03 section 4, N-4): when no agent is in a model turn (no member `working`, the manager not mid-turn
 * outside `wait`) and at least one member is `waiting`, log `quiescent` and wake the manager once with "Every live
 * member is waiting and no agent is working". Queued items and held resumes do not block it (brief resolution 3).
 * Once per episode: it fires again only after a member worked, or for a different set of waiting members. Called
 * on entering `wait` and on every clock tick (stream C), and when the manager's turn ends. Returns whether it fired.
 */
export function checkQuiescence(rt: ForumRuntime): boolean {
	if (rt.stopped) return false;
	const st = dstate(rt);
	const members = [...rt.members.values()];
	if (members.some((m) => m.state === "working")) {
		st.quiescentKey = null;
		return false;
	}
	const waiting = members.filter((m) => m.state === "waiting").map((m) => m.name);
	if (waiting.length === 0) {
		st.quiescentKey = null;
		return false;
	}
	const manager = rt.agents.get(MANAGER);
	if (manager !== undefined && manager.running && box(rt, MANAGER).waiter === null) return false;
	const key = waiting.join(",");
	if (st.quiescentKey === key) return false;
	st.quiescentKey = key;
	const ev = rt.trace.emit({ kind: "quiescent", waiting });
	deliverTo(rt, MANAGER, { seq: ev.seq, kind: "quiescent", line: `Every live member is waiting and no agent is working (waiting: ${waiting.join(", ")}).`, event: ev });
	return true;
}
