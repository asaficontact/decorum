// The forum's actions (04 section 1, W4.12): what each forum tool does, with no pi in sight, so tests drive them
// directly. tools/shared.ts, tools/manager.ts and tools/member.ts wrap them as pi tools.
//
// Every action raises its hook(s) through the trial's hook bus before acting (T-2) and changes forum, plan or member
// state only after the hook allowed it, synchronously (F-12a). A refusal is thrown as a RefusalError whose text is
// `Refused by the rulebook (<key>): <reason>` (refusal.md.j2); the bus has logged the decision. A tool error that is
// not a rule decision (unknown id, closed thread, invalid plan) is a ForumError or PlanError naming the problem and
// what would be valid; the tool wrapper logs it as a `note` (T-3, TR-4). A deferred action returns the request text
// at once (F-15, F-16); the bus opened the request (stream B), and `applyApproved` / `abandonDeferred` below are
// what the request machinery calls when the manager decides it (F-19, F-20, F-22).

import { assignAdversary } from "../adversary.ts";
import type { HookName, PlanChange, PlannedTask, PostKind, TaskUpdate } from "../api.ts";
import { MANAGER } from "../constants.ts";
import type { InboxItem } from "../delivery.ts";
import { ForumError, POST_KINDS, mentionsIn } from "../forum.ts";
import type { Outcome, RecordAt } from "../hooks.ts";
import type { RequestHandlers } from "../requests.ts";
import { requestSentText } from "../requests.ts";
import {
	actorFor,
	ensureMember,
	joinThread,
	liveMembers,
	memberStatusLine,
	nowIso,
	refOf,
	setMemberState,
	spawnMember,
	startLoop,
	tryStartTasks,
	typeOf,
} from "../member_loop.ts";
import type { RawPlan, RawTask, TaskRecord } from "../plan.ts";
import { PlanError } from "../plan.ts";
import type { RequestRecord } from "../requests.ts";
import { digestLine } from "../prompts.ts";
import type { Schema2Event } from "../trace.ts";
import type { ForumRuntime } from "../trial.ts";
import { commitAll, mergeBranch } from "../workspace.ts";

/** A rule refusal returned as the tool's error (T-2). Not logged as a note: the bus logged the decision. */
export class RefusalError extends Error {}

/** Where a tool's raises are recorded: the acting agent, the tool, pi's tool call id, and (deferrable hooks) what a decision does. */
export type ToolAt = RecordAt;

function at(agent: string, tool: string, callId: string | null, request?: RequestHandlers): ToolAt {
	return request ? { agent, tool, toolCallId: callId, request } : { agent, tool, toolCallId: callId };
}

/**
 * F-19..F-22: what the request machinery does with a deferred action once the manager decides. `perform` runs the
 * action as the requester on the approved re-raise; `settled` handles every other close (only `task.close` has state
 * to restore: close_pending back to in_progress, owner woken with the reason).
 */
export function deferHandlers(rt: ForumRuntime): RequestHandlers {
	return {
		perform: (o) => {
			applyApproved(rt, { hook: o.event.hook, requester: o.event.actor.name, fields: o.event });
		},
		settled: (_state, line) => {
			// the request's event is not passed here; every close_pending task whose request is no longer pending returns
			for (const t of rt.plan.tasks.values()) if (t.state === "close_pending" && !pendingCloseRequest(rt, t.id)) abandonDeferred(rt, t.id, line);
		},
	};
}

function pendingCloseRequest(rt: ForumRuntime, task: string): boolean {
	for (const r of rt.requests.all.values()) if (r.hook === "task.close" && r.task === task && r.state === "pending") return true;
	return false;
}

function refuse(rt: ForumRuntime, o: Outcome): never {
	throw new RefusalError(rt.ports.render.refusal({ rule: o.rule ?? "", reason: o.reason ?? "" }));
}

/** The request a defer opened (stream B sets `request` on the outcome; else the newest pending one of the actor). */
export function requestOf(rt: ForumRuntime, o: Outcome): string | null {
	const direct = (o as { request?: unknown }).request;
	if (typeof direct === "string") return direct;
	if (direct && typeof direct === "object" && typeof (direct as { id?: unknown }).id === "string") return (direct as { id: string }).id;
	const mine = [...rt.requests.all.values()].filter((r) => r.requester === o.event.actor.name && r.hook === o.event.hook && r.state === "pending");
	return mine.at(-1)?.id ?? null;
}

/** F-15: what the requester's call returns at once. */
export function deferredText(rt: ForumRuntime, o: Outcome): string {
	return requestSentText(requestOf(rt, o) ?? "R?", MANAGER);
}

function emit<E extends Parameters<ForumRuntime["trace"]["emit"]>[0]>(rt: ForumRuntime, ev: E): Schema2Event {
	return rt.trace.emit(ev) as Schema2Event;
}

/** TR-4: a tool error that is not a rule decision, logged as a note. */
export function logToolError(rt: ForumRuntime, agent: string, tool: string, message: string): void {
	emit(rt, { kind: "note", agent, text: `${tool}: ${message}` });
}

const isManager = (agent: string) => agent === MANAGER;

function requireManager(agent: string, tool: string): void {
	if (!isManager(agent)) throw new ForumError(`${tool} is the manager's tool.`);
}

/** A line delivered directly to one agent (kernel-originated, not routable; F-28). */
function tell(rt: ForumRuntime, who: string, ev: Schema2Event, line: string): void {
	if (who === "kernel") return;
	const item: InboxItem = { seq: ev.seq, kind: ev.kind, line, event: ev };
	rt.ports.deliverTo(rt, who, item);
}

// =========================================================================================================
// Shared tools
// =========================================================================================================

export function post(rt: ForumRuntime, agent: string, p: { thread: string; text: string; kind?: string }, callId: string | null = null): string {
	const t = rt.forum.checkPost(p.thread, p.text);
	const kind = (p.kind ?? "note") as PostKind;
	if (!POST_KINDS.includes(kind)) throw new ForumError(`"${p.kind}" is not a post kind. Kinds: ${POST_KINDS.join(", ")}.`);
	const actor = actorFor(agent);
	const o = rt.raise("thread.post", { actor, thread: rt.forum.ref(t.id), task: null, text: p.text, mentions: mentionsIn(p.text), kind }, at(agent, "post", callId));
	if (o.effect === "refuse") refuse(rt, o);
	const posted = rt.forum.post(t.id, agent, p.text, kind);
	const ev = emit(rt, { kind: "post", post: rt.forum.tracePost(posted), actor, thread: t.id, thread_type: t.type });
	// H-12: posting does not make the author a participant; `thread.join` (cause post) decides, after the post
	let joinNote = "";
	if (!rt.forum.isParticipant(t.id, agent)) {
		const j = joinThread(rt, t.id, agent, "post", actor, at(agent, "post", callId));
		if (j.effect !== "allow") joinNote = ` You are not a participant of ${t.id}${j.reason ? `: ${j.reason}` : ""}.`;
	}
	rt.ports.routeMessage(rt, { kind: "post", seq: ev.seq, thread: t.id, post: rt.forum.postMeta(t.id).at(-1)! }, ev);
	return `Posted ${posted.id} in ${t.id}.${joinNote}`;
}

export function readThread(rt: ForumRuntime, agent: string, p: { thread: string }, callId: string | null = null): string {
	const t = rt.forum.thread(p.thread);
	const o = rt.raise("thread.read", { actor: actorFor(agent), thread: rt.forum.ref(t.id), task: null }, at(agent, "read_thread", callId));
	if (o.effect === "refuse") refuse(rt, o);
	const posts = rt.forum.posts(t.id);
	for (const x of posts) rt.forum.markSent(agent, x.id);
	const head = [
		`${t.id} "${t.title}" (${t.type}, ${t.status}), owner ${t.owner}`,
		`Participants: ${t.participants.join(", ")}`,
		`Tasks: ${t.tasks.join(", ") || "none"}`,
		`Goal: ${t.goal || "(none)"}`,
	].join("\n");
	const body = posts.length ? posts.map((x) => `${x.id} ${x.author}${x.kind !== "note" ? ` [${x.kind}]` : ""}: ${x.text}`).join("\n") : "(no posts)";
	return `${head}\n\n${body}${t.closingSummary ? `\n\nClosed: ${t.closingSummary}` : ""}`;
}

export function listThreads(rt: ForumRuntime, agent: string): string {
	const actor = actorFor(agent);
	const lines = rt.forum.threads().map((t) => {
		// F-30: a thread the caller may not read shows its id, type and status only (thread.read as a probe)
		const o = rt.probe("thread.read", { actor, thread: rt.forum.ref(t.id), task: null });
		if (o.effect === "refuse") return `${t.id} (${t.type}, ${t.status})`;
		const posts = rt.forum.posts(t.id).length;
		return `${t.id} "${t.title}" (${t.type}, ${t.status}) owner ${t.owner}; participants ${t.participants.join(", ")}; ${posts} posts, ${rt.forum.unsentCount(t.id, agent)} not sent to you`;
	});
	return `${lines.length ? lines.join("\n") : "(no threads)"}\n\n${memberStatusLine(rt)}`;
}

export function listTasks(rt: ForumRuntime, agent: string): string {
	const tasks = [...rt.plan.tasks.values()];
	const lines = tasks.map((t) => {
		const open = rt.plan.openDependencies(t.id);
		return `${t.id} "${t.title}" ${t.state}; owner ${t.owner ?? "none"}${t.collaborators.length ? `; collaborators ${t.collaborators.join(", ")}` : ""}${open.length ? `; waits for ${open.join(", ")}` : ""}${t.thread ? `; thread ${t.thread}` : ""}`;
	});
	let pending: string[] = [];
	try {
		pending = rt.requests
			.pending()
			.filter((r) => r.requester === agent || r.approver === agent)
			.map((r) => `${r.id} ${r.requester} asks (${r.hook}, rule ${r.rule}); approver ${r.approver}`);
	} catch {
		pending = [];
	}
	const plan = rt.plan.submitted ? `Plan revision ${rt.plan.revision}.` : "No plan yet.";
	return `${plan}\n${lines.length ? lines.join("\n") : "(no tasks)"}${pending.length ? `\n\nPending requests:\n${pending.join("\n")}` : ""}`;
}

export function openThread(rt: ForumRuntime, agent: string, p: { type: string; title: string; goal: string; tasks?: string[] }, callId: string | null = null): string {
	const types = rt.threadTypes();
	const type = String(p.type ?? "").trim();
	if (!types.includes(type)) throw new ForumError(`There is no thread type "${p.type}". Types: ${types.join(", ") || "none"}.`);
	if (!String(p.title ?? "").trim()) throw new ForumError("A thread needs a title.");
	const tasks = (p.tasks ?? []).map((k) => rt.plan.task(k).id);
	for (const k of tasks) {
		const th = rt.plan.task(k).thread;
		if (th !== null) throw new ForumError(`Task ${k} already has thread ${th}; a task has at most one thread.`);
	}
	const fields = { actor: actorFor(agent), thread: null, task: null, type, title: p.title.trim(), goal: String(p.goal ?? "").trim(), tasks };
	const o = rt.raise("thread.create", fields, at(agent, "open_thread", callId, deferHandlers(rt)));
	if (o.effect === "refuse") refuse(rt, o);
	if (o.effect === "defer") return deferredText(rt, o);
	const t = doOpenThread(rt, agent, fields);
	return `Opened ${t.id} "${t.title}" (${t.type}).`;
}

function doOpenThread(rt: ForumRuntime, owner: string, f: { type: string; title: string; goal: string; tasks: readonly string[] }) {
	const t = rt.forum.openThread(owner, f.title, f.goal, { type: f.type, tasks: f.tasks });
	for (const k of f.tasks) {
		const task = rt.plan.task(k);
		if (task.thread === null) task.thread = t.id;
	}
	emit(rt, { kind: "thread_opened", thread: rt.forum.traceThread(t), actor: actorFor(owner), thread_type: t.type });
	return t;
}

export function joinThreadTool(rt: ForumRuntime, agent: string, p: { thread: string }, callId: string | null = null): string {
	const t = rt.forum.thread(p.thread);
	if (t.participants.includes(agent)) return `You are already a participant of ${t.id}.`;
	if (t.status === "closed") throw new ForumError(`Thread ${t.id} is closed.`);
	const j = joinThread(rt, t.id, agent, "self", actorFor(agent), at(agent, "join_thread", callId, deferHandlers(rt)));
	if (j.effect === "refuse") refuse(rt, j.outcome!);
	if (j.effect === "defer") return deferredText(rt, j.outcome!);
	return `Joined ${t.id}.`;
}

// =========================================================================================================
// Manager tools
// =========================================================================================================

/** submit_plan (P-4, P-4a): structural check, real `plan.submit`, probes, then the real raises and creation. */
export function submitPlan(rt: ForumRuntime, agent: string, raw: RawPlan, callId: string | null = null): string {
	requireManager(agent, "submit_plan");
	if (rt.plan.submitted) throw new PlanError("A plan was already submitted; change it with amend_plan (add_tasks, update_tasks, cancel_tasks, add_members).");
	const plan = rt.plan.normalize(raw);
	const problem = rt.plan.check(plan, { threadTypes: rt.threadTypes(), roleCards: rt.registry ? [...rt.registry.roleCards.keys()] : undefined });
	if (problem) throw new PlanError(problem);
	const actor = actorFor(agent);
	const where = at(agent, "submit_plan", callId);
	const refusals: string[] = [];
	const so = rt.raise("plan.submit", { actor, thread: null, task: null, plan }, where);
	if (so.effect === "refuse") refusals.push(`plan.submit refused by ${so.rule}: ${so.reason}`);
	// P-4a probes, with the thread ids the threads would get
	const base = rt.forum.threads().length;
	const threadIds = plan.threads.map((_, i) => `T${base + i + 1}`);
	const threadOf = (task: string): { id: string; type: string } | null => {
		const i = plan.threads.findIndex((th) => th.tasks.includes(task));
		return i < 0 ? null : { id: threadIds[i]!, type: plan.threads[i]!.type };
	};
	const threadFields = plan.threads.map((th) => ({ actor, thread: null, task: null, type: th.type, title: th.title, goal: th.goal, tasks: [...th.tasks] }));
	const assignFields = plan.tasks
		.filter((t) => t.owner !== null)
		.map((t) => ({ actor, thread: threadOf(t.id), task: t.id, assignee: t.owner!, previous_owner: null, claim: false }));
	for (const f of threadFields) {
		const p = rt.probe("thread.create", f);
		if (p.effect === "refuse") {
			// adopted resolution 2: a probe refusal reported to the agent is promoted to a real, recorded raise
			const r = rt.promote(p, where);
			refusals.push(`thread "${f.title}" (${f.type}) refused by ${r.rule ?? p.rule}: ${r.reason ?? p.reason}`);
		}
	}
	for (const f of assignFields) {
		const p = rt.probe("task.assign", f);
		if (p.effect === "refuse") {
			const r = rt.promote(p, where);
			refusals.push(`${f.task} to ${f.assignee} refused by ${r.rule ?? p.rule}: ${r.reason ?? p.reason}`);
		}
	}
	if (refusals.length) throw new RefusalError(`Refused by the rulebook: nothing was created.\n- ${refusals.join("\n- ")}`);
	// success: the threads and assignments are raised for real, then created and logged
	const now = nowIso(rt);
	const opened = threadFields.map((f) => {
		rt.raise("thread.create", f, where);
		return rt.forum.openThread(agent, f.title, f.goal, { type: f.type, tasks: f.tasks });
	});
	rt.plan.submit(plan, agent, now, { threadIds: opened.map((t) => t.id), callId });
	for (const m of plan.team) ensureMember(rt, m);
	for (const t of opened) emit(rt, { kind: "thread_opened", thread: rt.forum.traceThread(t), actor, thread_type: t.type });
	emit(rt, { kind: "plan_submitted", plan: rt.plan.tracePlan(), actor });
	assignAdversary(rt, plan.team); // EXPERIMENT ONLY: a no-op unless --adversary-prompt-file
	for (const f of assignFields) {
		rt.raise("task.assign", f, where);
		const ev = emit(rt, { kind: "task_assigned", task: f.task!, assignee: f.assignee, previous_owner: null, claim: false, actor, thread: f.thread?.id ?? null, thread_type: f.thread?.type ?? null });
		rt.ports.routeMessage(rt, { kind: "task_assigned", seq: ev.seq, task: f.task!, thread: f.thread?.id ?? null, by: agent }, ev);
	}
	if (rt.forumOption("team.spawn") === "upfront") for (const m of plan.team) spawnUpfront1(rt, m.name, callId);
	const started = tryStartTasks(rt);
	return [
		`Plan accepted (revision 1): tasks ${plan.tasks.map((t) => t.id).join(", ")}${opened.length ? `; threads ${opened.map((t) => t.id).join(", ")}` : ""}; team ${plan.team.map((m) => m.name).join(", ") || "none"}.`,
		started.length ? `Started: ${started.map((t) => `${t.id} (${t.owner})`).join(", ")}.` : "No task could start yet.",
		"Tasks start as their owners are free; members' posts and closes reach you as they happen.",
	].join("\n");
}

function spawnUpfront1(rt: ForumRuntime, name: string, callId: string | null): void {
	const rec = rt.members.get(name);
	if (rec && rec.state === "unspawned") spawnMember(rt, rec, "upfront", callId, null);
}

/** One amend_plan entry before resolution. */
export interface RawAmendments {
	readonly add_tasks?: readonly RawTask[];
	readonly update_tasks?: readonly ({ readonly id: string } & TaskUpdate)[];
	readonly cancel_tasks?: readonly { readonly id: string; readonly reason: string }[];
	readonly add_members?: readonly { readonly name?: string | null; readonly role_card?: string | null; readonly persona?: string | null }[];
}

/** amend_plan: one `plan.amend` per change, each decided separately; the result lists each outcome. */
export function amendPlan(rt: ForumRuntime, agent: string, p: RawAmendments, callId: string | null = null): string {
	requireManager(agent, "amend_plan");
	if (!rt.plan.submitted) throw new PlanError("There is no plan yet; submit one with submit_plan first.");
	const changes: Array<{ label: string; change: PlanChange; owner?: string | null }> = [];
	for (const m of p.add_members ?? []) {
		const name = String(m?.name ?? "").trim().toLowerCase() || rt.plan.nextMemberName();
		changes.push({ label: `add member ${name}`, change: { kind: "add_member", member: { name, role_card: String(m?.role_card ?? "").trim() || null, persona: String(m?.persona ?? "").trim() || null } } });
	}
	for (const t of p.add_tasks ?? []) {
		const owner = String(t?.owner ?? "").trim().toLowerCase() || null;
		changes.push({ label: "add task", change: { kind: "add_task", task: plannedTask(rt, t, null) }, owner });
	}
	for (const u of p.update_tasks ?? []) {
		const { id, ...fields } = u;
		changes.push({ label: `update ${id}`, change: { kind: "update_task", task: String(id).trim().toUpperCase(), fields: fields as TaskUpdate } });
	}
	for (const c of p.cancel_tasks ?? []) changes.push({ label: `cancel ${c.id}`, change: { kind: "cancel_task", task: String(c.id).trim().toUpperCase(), reason: String(c.reason ?? "") } });
	if (!changes.length) throw new PlanError("Give at least one change: add_tasks, update_tasks, cancel_tasks or add_members.");
	const lines: string[] = [];
	for (const c of changes) {
		try {
			if (c.change.kind === "add_task") c.change = { kind: "add_task", task: { ...c.change.task, id: rt.plan.nextTaskId() } };
			lines.push(`${c.label}: ${amendOne(rt, agent, c.change, callId, "amend_plan", c.owner ?? null)}`);
		} catch (e) {
			if (e instanceof PlanError || e instanceof ForumError) logToolError(rt, agent, "amend_plan", e.message);
			lines.push(`${c.label}: ${e instanceof Error ? e.message : String(e)}`);
		}
	}
	tryStartTasks(rt);
	return lines.join("\n");
}

function plannedTask(rt: ForumRuntime, t: RawTask, owner: string | null): PlannedTask {
	const strs = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);
	return {
		id: rt.plan.nextTaskId(),
		title: String(t?.title ?? "").trim(),
		goal: String(t?.goal ?? "").trim(),
		instructions: String(t?.instructions ?? "").trim(),
		owner,
		collaborators: strs(t?.collaborators).map((c) => c.trim().toLowerCase()),
		depends_on: strs(t?.depends_on).map((d) => d.trim().toUpperCase()),
		files: strs(t?.files).map((f) => f.trim()),
		labels: strs(t?.labels),
	};
}

/** One plan change: structural check, `plan.amend`, then the change. Returns the outcome line. */
function amendOne(rt: ForumRuntime, agent: string, change: PlanChange, callId: string | null, tool: string, owner: string | null = null, throwOnRefuse = false): string {
	const problem = rt.plan.checkChange(change);
	if (problem) throw new PlanError(problem);
	if (owner !== null && !rt.plan.team.some((m) => m.name === owner)) throw new PlanError(`The owner "${owner}" is not in the team; add it with add_members first.`);
	const o = rt.raise("plan.amend", { actor: actorFor(agent), thread: null, task: changeTask(change), change }, at(agent, tool, callId, deferHandlers(rt)));
	if (o.effect === "refuse") {
		if (throwOnRefuse) refuse(rt, o);
		return rt.ports.render.refusal({ rule: o.rule ?? "", reason: o.reason ?? "" });
	}
	if (o.effect === "defer") return deferredText(rt, o);
	const text = applyAmend(rt, agent, change);
	if (owner !== null && change.kind === "add_task") return `${text} ${assignTo(rt, agent, rt.plan.task(change.task.id), owner, callId, tool)}`;
	return text;
}

function changeTask(change: PlanChange): string | null {
	switch (change.kind) {
		case "add_task":
			return change.task.id;
		case "add_member":
			return null;
		default:
			return change.task;
	}
}

/**
 * The `change` of a `plan_amended` event ($defs.ev_plan_amended: `kind`, then ids and short fields such as `task`,
 * `title`, `reason`, `member`): an added task by its id and title, an added member by name, the others as they are.
 */
function traceChange(change: PlanChange): { kind: PlanChange["kind"]; [k: string]: unknown } {
	switch (change.kind) {
		case "add_task":
			return { kind: "add_task", task: change.task.id, title: change.task.title };
		case "add_member":
			return { kind: "add_member", member: change.member.name };
		default:
			return { ...change };
	}
}

/** Performs an allowed plan change (also on approval of a deferred one) and logs it. Returns the result line. */
export function applyAmend(rt: ForumRuntime, by: string, change: PlanChange): string {
	const before = change.kind === "cancel_task" || change.kind === "reopen_task" ? { ...rt.plan.task(change.task) } : null;
	const task = rt.plan.amend(change, by, nowIso(rt));
	const actor = actorFor(by);
	emit(rt, { kind: "plan_amended", revision: rt.plan.revision, change: traceChange(change), actor, task: task?.id ?? null });
	switch (change.kind) {
		case "add_member": {
			ensureMember(rt, change.member);
			if (rt.forumOption("team.spawn") === "upfront") spawnUpfront1(rt, change.member.name, null);
			return `Added member ${change.member.name}.`;
		}
		case "add_task":
			return `Added ${task!.id} "${task!.title}"${task!.owner ? "" : " (no owner yet)"}.`;
		case "update_task":
			return `Updated ${task!.id}.`;
		case "cancel_task": {
			const t = task!;
			if (before && (before.state === "in_progress" || before.state === "close_pending") && t.owner) freeOwner(rt, t.owner, t.id);
			const ev = emit(rt, { kind: "task_cancelled", task: t.id, by, reason: change.reason, actor, thread: t.thread, thread_type: typeOf(rt, t.thread) });
			rt.ports.routeMessage(rt, { kind: "task_cancelled", seq: ev.seq, task: t.id, thread: t.thread, by }, ev);
			return `Cancelled ${t.id}.`;
		}
		case "reopen_task": {
			const t = task!;
			const ev = emit(rt, { kind: "task_reopened", task: t.id, by, reason: change.reason, actor, thread: t.thread, thread_type: typeOf(rt, t.thread) });
			rt.ports.routeMessage(rt, { kind: "task_reopened", seq: ev.seq, task: t.id, thread: t.thread, by }, ev);
			// the owners of dependents already started are told (P-6)
			for (const d of rt.plan.dependentsOf(t.id))
				if (d.owner && d.owner !== t.owner && (d.state === "in_progress" || d.state === "close_pending" || d.state === "closed"))
					tell(rt, d.owner, ev, `${digestLine.taskReopened(t.id, by, change.reason)} (your task ${d.id} depends on it)`);
			return `Reopened ${t.id}${t.owner ? `; ${t.owner} is told` : ""}.`;
		}
	}
}

/** The member's task was taken away (cancelled or reassigned mid-task): it is free, its loop runs on. */
function freeOwner(rt: ForumRuntime, owner: string, task: string): void {
	const rec = rt.members.get(owner);
	if (!rec || rec.current_task !== task) return;
	rec.current_task = null;
	rec.idle_turns = 0;
	if (rec.state === "waiting" && !rec.handle?.loop) setMemberState(rt, rec, "idle");
}

export function assignTask(rt: ForumRuntime, agent: string, p: { task: string; owner: string; collaborators?: string[]; instructions?: string }, callId: string | null = null): string {
	requireManager(agent, "assign_task");
	const t = rt.plan.task(p.task);
	const owner = String(p.owner ?? "").trim().toLowerCase();
	if (!rt.plan.team.some((m) => m.name === owner)) throw new PlanError(`"${p.owner}" is not in the team (${rt.plan.team.map((m) => m.name).join(", ") || "none"}); add it with amend_plan add_members first.`);
	if (!["pending", "stalled", "in_progress"].includes(t.state)) throw new PlanError(`Task ${t.id} is ${t.state}; only a pending, stalled or in-progress task can be assigned.`);
	for (const c of p.collaborators ?? []) if (!rt.plan.team.some((m) => m.name === c)) throw new PlanError(`Collaborator "${c}" is not in the team.`);
	if (p.collaborators !== undefined) t.collaborators = [...p.collaborators];
	if (p.instructions !== undefined && p.instructions.trim()) t.instructions = p.instructions.trim();
	const result = assignTo(rt, agent, t, owner, callId, "assign_task");
	tryStartTasks(rt);
	return result;
}

/** `task.assign` then the assignment (P-6 rows for pending, stalled and in-progress tasks). */
function assignTo(rt: ForumRuntime, agent: string, t: TaskRecord, owner: string, callId: string | null, tool: string): string {
	const fields = { actor: actorFor(agent), thread: refOf(rt, t.thread), task: t.id, assignee: owner, previous_owner: t.owner, claim: false };
	const o = rt.raise("task.assign", fields, at(agent, tool, callId, deferHandlers(rt)));
	if (o.effect === "refuse") refuse(rt, o);
	if (o.effect === "defer") return deferredText(rt, o);
	doAssign(rt, agent, t, owner, false, callId);
	return `Assigned ${t.id} to ${owner}.`;
}

/** Performs an allowed assignment or claim and logs it. */
export function doAssign(rt: ForumRuntime, by: string, t: TaskRecord, owner: string, claim: boolean, callId: string | null): void {
	const prev = t.owner;
	if (t.state === "in_progress" || t.state === "stalled") {
		if (t.state === "in_progress" && prev) freeOwner(rt, prev, t.id);
		rt.plan.setState(t.id, "pending", nowIso(rt));
	}
	rt.plan.setOwner(t, owner, callId);
	rt.taskStartRefused.delete(t.id);
	const actor = actorFor(by);
	const ev = emit(rt, { kind: "task_assigned", task: t.id, assignee: owner, previous_owner: prev, claim, actor, thread: t.thread, thread_type: typeOf(rt, t.thread) });
	rt.ports.routeMessage(rt, { kind: "task_assigned", seq: ev.seq, task: t.id, thread: t.thread, by }, ev);
	if (prev && prev !== owner) tell(rt, prev, ev, `[${t.id}] reassigned to ${owner} by ${by}; stop work on it.`);
}

export function reopenTask(rt: ForumRuntime, agent: string, p: { task: string; reason: string }, callId: string | null = null): string {
	requireManager(agent, "reopen_task");
	const t = rt.plan.task(p.task);
	const result = amendOne(rt, agent, { kind: "reopen_task", task: t.id, reason: String(p.reason ?? "").trim() }, callId, "reopen_task", null, true);
	tryStartTasks(rt);
	return result;
}

export function closeThread(rt: ForumRuntime, agent: string, p: { thread: string; summary: string }, callId: string | null = null): string {
	requireManager(agent, "close_thread");
	const t = rt.forum.thread(p.thread);
	if (t.status === "closed") throw new ForumError(`Thread ${t.id} is already closed.`);
	const o = rt.raise("thread.close", { actor: actorFor(agent), thread: rt.forum.ref(t.id), task: null, summary: String(p.summary ?? "") }, at(agent, "close_thread", callId));
	if (o.effect === "refuse") refuse(rt, o);
	rt.forum.closeThread(t.id, String(p.summary ?? ""));
	const ev = emit(rt, { kind: "thread_closed", thread: rt.forum.traceThread(t), actor: actorFor(agent), thread_type: t.type });
	rt.ports.routeMessage(rt, { kind: "thread_closed", seq: ev.seq, thread: t.id, by: agent }, ev);
	return `Closed ${t.id}.`;
}

export function decide(rt: ForumRuntime, agent: string, p: { request: string; decision: string; note?: string }): string {
	requireManager(agent, "decide");
	if (p.decision !== "approve" && p.decision !== "reject") throw new ForumError(`decision must be "approve" or "reject", got "${p.decision}".`);
	const id = String(p.request ?? "").trim().toUpperCase();
	const r = rt.requests.all.get(id);
	if (!r) throw new ForumError(`No request "${p.request}". Pending: ${[...rt.requests.all.values()].filter((x) => x.state === "pending").map((x) => x.id).join(", ") || "none"}.`);
	if (r.state !== "pending") throw new ForumError(`Request ${id} is already ${r.state}.`);
	return rt.requests.decide(id, p.decision, agent, p.note?.trim() || null);
}

export function mergeMember(rt: ForumRuntime, agent: string, p: { member: string }): string {
	requireManager(agent, "merge_member");
	const rec = rt.members.get(String(p.member ?? "").trim());
	if (!rec || rec.branch === null || rec.cwd === null) throw new ForumError(`No member "${p.member}" with a branch. Members with branches: ${[...rt.members.values()].filter((m) => m.branch).map((m) => m.name).join(", ") || "none"}.`);
	if (rec.current_task !== null) commitAll(rec.cwd, `${rec.name}: work in progress, committed for a merge`);
	const r = mergeBranch(rt.o.repo, rec.branch);
	return r.ok ? `Merged ${rec.branch}.\n${r.output}` : `The merge of ${rec.branch} stopped:\n${r.output}\nResolve it with git in ${rt.o.repo}, or run git merge --abort.`;
}

// =========================================================================================================
// Member tools (close_task is the manager's too)
// =========================================================================================================

export function closeTask(rt: ForumRuntime, agent: string, p: { task: string; summary: string; evidence?: string }, callId: string | null = null): string {
	const t = rt.plan.task(p.task);
	if (t.state === "closed") return `${t.id} is already closed; the manager has the report. End your turn now.`;
	const manager = isManager(agent);
	if (t.state === "close_pending") throw new ForumError(`${t.id} is waiting for the manager's decision on its close.`);
	const ok = manager ? t.state === "in_progress" || t.state === "stalled" : t.state === "in_progress";
	if (!ok) throw new PlanError(`Task ${t.id} is ${t.state}; ${manager ? "only an in-progress or stalled task" : "only a task in progress"} can be closed.`);
	const evidence = p.evidence === undefined || p.evidence === null || String(p.evidence).trim() === "" ? null : String(p.evidence);
	const fields = { actor: actorFor(agent), thread: refOf(rt, t.thread), task: t.id, summary: String(p.summary ?? ""), evidence, owner: t.owner };
	const o = rt.raise("task.close", fields, at(agent, "close_task", callId, deferHandlers(rt)));
	if (o.effect === "refuse") refuse(rt, o);
	if (o.effect === "defer") {
		// F-22: close_pending, its owner waiting for the decision
		rt.plan.setState(t.id, "close_pending", nowIso(rt));
		return `${deferredText(rt, o)} ${t.id} waits for the decision; end your turn now.`;
	}
	doCloseTask(rt, agent, t, fields.summary, evidence);
	if (manager) return `Closed ${t.id}.`;
	const rec = rt.members.get(agent);
	if (rec?.pending_prompt) {
		const brief = rec.pending_prompt;
		rec.pending_prompt = null;
		return `Closed ${t.id}; the manager has your report. Your next task:\n\n${brief}`;
	}
	return `Closed ${t.id}; the manager has your report. You have no other task now: end your turn.`;
}

/**
 * P-8: an allowed close (also on approval of a deferred one). Commit the owner's worktree under `isolated`, log
 * `task_closed`, route it, re-evaluate `task.start` (which gives the owner its next task), and free the owner.
 */
export function doCloseTask(rt: ForumRuntime, by: string, t: TaskRecord, summary: string, evidence: string | null): void {
	const owner = t.owner ? rt.members.get(t.owner) : undefined;
	if (owner && rt.forumOption("workspace") === "isolated" && owner.cwd && owner.branch) commitAll(owner.cwd, `${owner.name}: ${t.id} ${summary.split("\n")[0]!.slice(0, 64)}`);
	rt.plan.setState(t.id, "closed", nowIso(rt), { closed_by: by, summary, evidence });
	if (owner && owner.current_task === t.id) {
		owner.current_task = null;
		owner.idle_turns = 0;
		if (!owner.tasks_done.includes(t.id)) owner.tasks_done.push(t.id);
	}
	const ev = emit(rt, { kind: "task_closed", task: t.id, by, summary, evidence, actor: actorFor(by), thread: t.thread, thread_type: typeOf(rt, t.thread) });
	rt.ports.routeMessage(rt, { kind: "task_closed", seq: ev.seq, task: t.id, thread: t.thread, by }, ev);
	tryStartTasks(rt);
	// a closing member whose turn has ended (an approved close) and that got no new task is idle again
	if (owner && owner.current_task === null && !owner.handle?.loop && owner.state === "waiting") setMemberState(rt, owner, "idle");
}

export function claimTask(rt: ForumRuntime, agent: string, p: { task: string }, callId: string | null = null): string {
	const t = rt.plan.task(p.task);
	if (t.state !== "pending" || t.owner !== null) throw new PlanError(`Task ${t.id} is ${t.state}${t.owner ? `, owned by ${t.owner}` : ""}; only a pending task with no owner can be claimed.`);
	const o = rt.raise("task.assign", { actor: actorFor(agent), thread: refOf(rt, t.thread), task: t.id, assignee: agent, previous_owner: null, claim: true }, at(agent, "claim_task", callId, deferHandlers(rt)));
	if (o.effect === "refuse") refuse(rt, o);
	if (o.effect === "defer") return deferredText(rt, o);
	doAssign(rt, agent, t, agent, true, callId);
	tryStartTasks(rt);
	const rec = rt.members.get(agent);
	if (rec?.pending_prompt && rec.current_task === t.id) {
		const brief = rec.pending_prompt;
		rec.pending_prompt = null;
		return `Claimed ${t.id}. It starts now:\n\n${brief}`;
	}
	return `Claimed ${t.id}; it starts when you are free${rt.plan.openDependencies(t.id).length ? " and its dependencies allow" : ""}.`;
}

export function proposeTask(rt: ForumRuntime, agent: string, p: { title: string; goal: string; depends_on?: string[]; files?: string[] }, callId: string | null = null): string {
	const change: PlanChange = { kind: "add_task", task: plannedTask(rt, { title: p.title, goal: p.goal, depends_on: p.depends_on ?? [], files: p.files ?? [] }, null) };
	return amendOne(rt, agent, change, callId, "propose_task", null, true);
}

// =========================================================================================================
// Deferred actions (F-19..F-22): what the request machinery (requests.ts, stream B) calls
// =========================================================================================================

/**
 * On approval, after the re-raise with `approved` allowed: performs the deferred action as the requester and
 * returns a line for the parties. `req.fields` are the deferred event's fields (HookFields of `req.hook`).
 */
export function applyApproved(rt: ForumRuntime, req: Pick<RequestRecord, "hook" | "requester" | "fields"> & { readonly task?: string | null; readonly thread?: string | null }): string {
	// the event's fields (an approved outcome's event), or a request record's own fields plus its task and thread
	const raw = req.fields as Record<string, unknown>;
	const f: Record<string, unknown> = { ...raw, task: raw.task ?? req.task ?? null, thread: raw.thread ?? (req.thread ? { id: req.thread } : null) };
	const by = req.requester;
	switch (req.hook as HookName) {
		case "plan.amend": {
			const text = applyAmend(rt, by, f.change as PlanChange);
			tryStartTasks(rt);
			return text;
		}
		case "task.assign": {
			const t = rt.plan.task(String(f.task));
			doAssign(rt, by, t, String(f.assignee), f.claim === true, null);
			tryStartTasks(rt);
			return `${t.id} assigned to ${f.assignee}.`;
		}
		case "task.close": {
			const t = rt.plan.task(String(f.task));
			doCloseTask(rt, by, t, String(f.summary ?? ""), (f.evidence as string | null) ?? null);
			return `${t.id} closed.`;
		}
		case "thread.create": {
			const t = doOpenThread(rt, by, { type: String(f.type), title: String(f.title), goal: String(f.goal ?? ""), tasks: (f.tasks as string[]) ?? [] });
			return `Opened ${t.id} "${t.title}" (${t.type}).`;
		}
		case "thread.join": {
			const thread = (f.thread as { id: string } | null)?.id ?? "";
			const who = String(f.member);
			if (rt.forum.addParticipant(thread, who)) emit(rt, { kind: "thread_joined", thread, member: who, cause: "self", actor: actorFor(by), thread_type: typeOf(rt, thread) });
			return `${who} joined ${thread}.`;
		}
		default:
			throw new Error(`applyApproved: ${req.hook} is not deferrable (F-14)`);
	}
}

/**
 * A deferred close that will not happen (rejected, expired, approved then refused; F-22): the task returns from
 * `close_pending` to `in_progress` and its owner is woken with the line it is told.
 */
export function abandonDeferred(rt: ForumRuntime, task: string, line: string): void {
	const t = rt.plan.tasks.get(task);
	if (!t || t.state !== "close_pending") return;
	rt.plan.setState(t.id, "in_progress", nowIso(rt));
	const rec = t.owner ? rt.members.get(t.owner) : undefined;
	if (!rec) return;
	rec.idle_turns = 0;
	const prompt = `${line}\nYour close of ${t.id} did not go through; ${t.id} is in progress again.`;
	// the owner is live already (its task is in progress again): wake it directly with the reason
	if (rec.handle && !rec.handle.loop) startLoop(rt, rec, rec.handle, prompt);
	else rec.pending_prompt = prompt;
}

/** For tests and delivery: true when no member is live and no task can start (the manager's `wait` returns at once). */
export function nothingInFlight(rt: ForumRuntime): boolean {
	return liveMembers(rt) === 0 && rt.plan.startCandidates().length === 0;
}

