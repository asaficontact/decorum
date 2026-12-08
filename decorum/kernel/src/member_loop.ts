// Members (Forum v2, M4 W4.11): the team entries of the plan, their lifecycle and their turns (02 section 3.1,
// 03 H-6, H-8..H-10, F-12a, P-7, P-8).
//
// - A member exists from the moment the plan (or an add_member amendment) names it, in state `unspawned`.
//   Its pi session is created when its first task starts (`team.spawn: on_assign`) or when the plan is accepted
//   (`upfront`), after `member.spawn` (count 1) allowed it. One session per member for the whole trial: a
//   second task is a new prompt in the same session.
// - The start chain (H-6, H-8): the kernel raises `task.start` (actor kernel) for a pending task whose owner has
//   no task in progress; if allowed and the owner is unspawned, `member.spawn` (cause `task`); if allowed, the
//   member is marked live and the task `in_progress` synchronously (F-12a), and the session is created through
//   the trial's action queue (K-10, `rt.assignLock`). Trace order: member_spawned, thread_joined (auto),
//   thread_joined (assignment), task_started. A refusal leaves the task pending; it is retried whenever a task
//   closes, the plan is amended or a member becomes idle, as a probe first (adopted resolution 1).
// - A turn that ends with the member's task still in progress is an idle turn (H-10): `member.idle` is raised
//   each time; the kernel nudges (`nudge.md.j2`) on turns 1..N-1 and stalls the task at N = `member.idle_turns`.
//   A turn ending with mail in the inbox gets a digest, not an idle count (resolution 4).
// - An idle member (no task in progress) is woken by a delivery subject to `member.resume` (wakeMember);
//   a refused resume keeps the mail and is retried (as a probe) when another member becomes idle or closes a task.
// - Deliveries to an unspawned member are held in its mailbox (delivery.ts) and handed over at spawn (invariant 9).

import { relative } from "node:path";
import type { Actor, IsoTime, MemberState, TeamEntry, ThreadRef } from "./api.ts";
import type { AgentHandle, Usage } from "./agents.ts";
import { runPrompt } from "./agents.ts";
import { MANAGER, WORKTREES_DIR } from "./constants.ts";
import type { InboxItem } from "./delivery.ts";
import { inboxOf, releaseIdleWait, setWaker, takeInbox } from "./delivery.ts";
import { memberPromptContext } from "./prompts.ts";
import { injectAdversaryPrompt } from "./adversary.ts";
import type { TaskRecord } from "./plan.ts";
import type { RecordAt } from "./hooks.ts";
import type { MemberEntry } from "./trace.ts";
import { errorText, log } from "./trace.ts";
import type { ForumRuntime } from "./trial.ts";
import { createIsolatedWorkspace } from "./workspace.ts";

/** One member as the kernel keeps it (ForumRuntime.members, by name; S-5 MemberView is derived from it). */
export interface MemberRecord {
	name: string;
	/** The role card's name (team/<name>.md), or null. */
	role_card: string | null;
	/** The plan's persona, or null (the member prompt then shows the card's body, if any). */
	persona: string | null;
	state: MemberState;
	/** Task ids in assignment order. */
	tasks: string[];
	current_task: string | null;
	tasks_done: string[];
	files_touched: string[];
	/** The tool call id of the action that caused the spawn (summary `members[].spawned_by`), or null. */
	spawned_by: string | null;
	spawned_at: IsoTime | null;
	last_active_at: IsoTime | null;
	/** Consecutive idle turns (H-10); reset on task start/resume/reopen (brief 4.4). */
	idle_turns: number;
	cwd: string | null;
	branch: string | null;
	/** sha256 of the rendered system prompt, or null before spawn. */
	system_prompt_sha256: string | null;
	/** Brief 4.5: text_chars of decisions on this member's actions plus notifications to it. */
	rule_text_chars: number;
	// Kernel-internal lifecycle fields (optional so records built elsewhere, e.g. in tests, stay valid):
	/** Inbox items delivered or queued before the session exists (invariant 9); handed over at spawn. */
	held?: InboxItem[];
	/** The pi session's handle once created. */
	handle?: AgentHandle | null;
	/** A prompt to run at the end of the current turn (a brief for a task that started mid-turn), or null. */
	pending_prompt?: string | null;
	/** The last `member.resume` refusal reason while a resume is held, else null (retried as a probe). */
	resume_refused?: string | null;
	/** The last `member.spawn` refusal reason, else null (retried as a probe). */
	spawn_refused?: string | null;
}

/** A new, unspawned member for a team entry. */
export function newMember(_rt: ForumRuntime, entry: TeamEntry): MemberRecord {
	return {
		name: entry.name,
		role_card: entry.role_card,
		persona: entry.persona,
		state: "unspawned",
		tasks: [],
		current_task: null,
		tasks_done: [],
		files_touched: [],
		spawned_by: null,
		spawned_at: null,
		last_active_at: null,
		idle_turns: 0,
		cwd: null,
		branch: null,
		system_prompt_sha256: null,
		rule_text_chars: 0,
		held: [],
		handle: null,
		pending_prompt: null,
		resume_refused: null,
		spawn_refused: null,
	};
}

/** Adds the team entry as an unspawned member unless it exists. */
export function ensureMember(rt: ForumRuntime, entry: TeamEntry): MemberRecord {
	let rec = rt.members.get(entry.name);
	if (!rec) rt.members.set(entry.name, (rec = newMember(rt, entry)));
	return rec;
}

// ---------------------------------------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------------------------------------

export const KERNEL: Actor = { name: "kernel", role: "kernel" };

export function actorFor(name: string): Actor {
	return name === "kernel" ? KERNEL : { name, role: name === MANAGER ? "manager" : "member" };
}

export function nowIso(rt: ForumRuntime): IsoTime {
	return new Date(rt.o.now()).toISOString();
}

/** The thread reference of a thread id, or null. */
export function refOf(rt: ForumRuntime, thread: string | null): ThreadRef | null {
	if (thread === null || !rt.forum.has(thread)) return null;
	return rt.forum.ref(thread);
}

/** The thread type of a thread id, or null. */
export function typeOf(rt: ForumRuntime, thread: string | null): string | null {
	return refOf(rt, thread)?.type ?? null;
}

/** Live members: working or waiting (03 section 4; `team.max_live` counts these). */
export function liveMembers(rt: ForumRuntime): number {
	let n = 0;
	for (const m of rt.members.values()) if (m.state === "working" || m.state === "waiting") n++;
	return n;
}

/** Sets a member's state, stamps its activity and keeps the trial's peak of live members. */
export function setMemberState(rt: ForumRuntime, rec: MemberRecord, state: MemberState): void {
	rec.state = state;
	rec.last_active_at = nowIso(rt);
	const live = liveMembers(rt);
	if (live > rt.stats.peak_live_members) rt.stats.peak_live_members = live;
}

/** The member status line (digests to the manager, list_threads, wait timeouts). */
export function memberStatusLine(rt: ForumRuntime): string {
	if (rt.members.size === 0) return "Members: none.";
	return `Members: ${[...rt.members.values()].map((m) => `${m.name} ${m.state}${m.current_task ? ` (${m.current_task})` : ""}`).join(", ")}.`;
}

/** How many items wait in an agent's v2 inbox (delivery.ts mailbox). */
export function mailCount(rt: ForumRuntime, name: string): number {
	return inboxOf(rt, name).length;
}

/** Drains an agent's inbox into one digest prompt (digest.md.j2). The manager's carries the member status line. */
export function digestOf(rt: ForumRuntime, h: AgentHandle): string {
	const items = takeInbox(rt, h.name);
	return rt.ports.render.digest({ lines: items.map((i) => i.line), status: h.name === MANAGER ? memberStatusLine(rt) : null });
}

// ---------------------------------------------------------------------------------------------------------
// Starting tasks (H-6) and spawning members (H-8)
// ---------------------------------------------------------------------------------------------------------

/** The brief of a task (brief.md.j2). */
export function briefFor(rt: ForumRuntime, t: TaskRecord): string {
	return rt.ports.render.brief({
		task: {
			id: t.id,
			title: t.title,
			goal: t.goal,
			instructions: t.instructions,
			files: [...t.files],
			labels: [...t.labels],
			depends_on: t.depends_on.map((d) => {
				const x = rt.plan.tasks.get(d);
				return { id: d, title: x?.title ?? "", state: x?.state ?? "pending", summary: x?.summary ?? null };
			}),
		},
		thread: refOf(rt, t.thread),
		collaborators: [...t.collaborators],
		manager: MANAGER,
	});
}

/**
 * H-6 for every task that may start now (pending, owned, owner free), in assignment order. Called after a plan is
 * accepted or amended, a task closes or is reassigned, and a member becomes idle. Returns the tasks started.
 */
export function tryStartTasks(rt: ForumRuntime): TaskRecord[] {
	if (rt.stopped) return [];
	const started: TaskRecord[] = [];
	for (const t of rt.plan.startCandidates()) {
		if (t.state !== "pending" || t.owner === null || rt.plan.currentTaskOf(t.owner) !== null) continue;
		if (startTask(rt, t)) started.push(t);
	}
	return started;
}

/**
 * Tries to start one task (H-6 then, for an unspawned owner, H-8). Each hook is raised for real the first time
 * and probed on a retry; a retry whose probe gives the same refusal logs nothing, one that allows or gives a new
 * reason is raised for real (adopted resolution 1). Returns true when the task started.
 */
export function startTask(rt: ForumRuntime, t: TaskRecord): boolean {
	const owner = t.owner!;
	const rec = rt.members.get(owner);
	if (!rec || rec.state === "stopped") return false;
	const fields = { actor: KERNEL, thread: refOf(rt, t.thread), task: t.id, member: owner, open_dependencies: rt.plan.openDependencies(t.id) };
	const last = rt.taskStartRefused.get(t.id);
	const where = { agent: "kernel", tool: "task.start" };
	let o;
	if (last !== undefined) {
		// resolution 1: a retry is a probe; on allow or a new reason it becomes a real raise
		const p = rt.probe("task.start", fields);
		if (p.effect === "refuse" && p.reason === last) return false;
		o = rt.promote(p, where);
	} else o = rt.raise("task.start", fields, where);
	if (o.effect === "refuse") {
		rt.taskStartRefused.set(t.id, o.reason ?? "");
		return false;
	}
	rt.taskStartRefused.delete(t.id);
	if (rec.state === "unspawned") {
		if (!spawnMember(rt, rec, "task", t.assigned_by_call, t)) return false;
		return true;
	}
	// an idle member handed a brief is woken (H-9; team.max_live counts it from now): a refusal leaves the task
	// pending, and onMemberIdle retries the start (Q-M4-17 orderings property: a reopened task of an idle owner)
	if (rec.state === "idle" && !resumeAllowed(rt, rec, { thread: t.thread, task: t.id, cause: "task_started" })) return false;
	beginTask(rt, rec, t);
	return true;
}

/** H-9 for one member: a real raise the first time, a probe on a retry with the same refusal (adopted resolution 1). */
function resumeAllowed(rt: ForumRuntime, rec: MemberRecord, at: { readonly thread: string | null; readonly task: string | null; readonly cause: string }): boolean {
	const fields = { actor: KERNEL, thread: refOf(rt, at.thread), task: at.task, member: rec.name, cause: at.cause };
	const where = { agent: "kernel", tool: "member.resume" };
	let o;
	if (rec.resume_refused != null) {
		const p = rt.probe("member.resume", fields);
		if (p.effect === "refuse" && p.reason === rec.resume_refused) return false;
		o = rt.promote(p, where);
	} else o = rt.raise("member.resume", fields, where);
	if (o.effect === "refuse") {
		rec.resume_refused = o.reason ?? "";
		return false;
	}
	rec.resume_refused = null;
	return true;
}

/** Marks the task in progress for its (spawned) owner and hands over the brief (synchronous part of a start). */
function markStarted(rt: ForumRuntime, rec: MemberRecord, t: TaskRecord): void {
	rt.plan.setState(t.id, "in_progress", nowIso(rt));
	rec.current_task = t.id;
	rec.idle_turns = 0;
	if (!rec.tasks.includes(t.id)) rec.tasks.push(t.id);
	setMemberState(rt, rec, "working");
}

/** The trace side of a start for a spawned member: the assignment join, `task_started`, and the brief. */
function beginTask(rt: ForumRuntime, rec: MemberRecord, t: TaskRecord): void {
	markStarted(rt, rec, t);
	announceStart(rt, rec, t);
	const brief = briefFor(rt, t);
	const h = rec.handle ?? null;
	if (h === null) {
		// the session is still being created (upfront spawn in the action queue): it starts with the brief
		rec.pending_prompt = brief;
		return;
	}
	if (h.loop) {
		// mid-turn (close_task hands it over in its result, else the loop runs it when the turn ends)
		rec.pending_prompt = brief;
		return;
	}
	startLoop(rt, rec, h, withHeld(rt, rec, brief));
}

/** thread_joined (assignment) for the owner and collaborators of the task's thread, then `task_started`. */
function announceStart(rt: ForumRuntime, rec: MemberRecord, t: TaskRecord): void {
	if (t.thread !== null && rt.forum.has(t.thread)) for (const who of [rec.name, ...t.collaborators]) joinThread(rt, t.thread, who, "assignment", KERNEL);
	rt.trace.emit({ kind: "task_started", task: t.id, member: rec.name, actor: KERNEL, thread: t.thread, thread_type: typeOf(rt, t.thread) });
}

/**
 * Raises `thread.join` and, when allowed, adds the participant and logs `thread_joined`. Returns the outcome's
 * effect (`allow` when the agent already is a participant).
 */
export function joinThread(rt: ForumRuntime, thread: string, who: string, cause: "self" | "assignment" | "auto" | "post", actor: Actor, at?: RecordAt): { effect: "allow" | "refuse" | "defer"; reason: string | null; outcome: ReturnType<ForumRuntime["raise"]> | null } {
	if (rt.forum.isParticipant(thread, who)) return { effect: "allow", reason: null, outcome: null };
	const o = rt.raise("thread.join", { actor, thread: rt.forum.ref(thread), task: null, member: who, cause }, at ?? { agent: actor.name, tool: "thread.join" });
	if (o.effect === "allow") {
		rt.forum.addParticipant(thread, who);
		rt.trace.emit({ kind: "thread_joined", thread, member: who, cause, actor, thread_type: rt.forum.thread(thread).type });
	}
	return { effect: o.effect, reason: o.reason, outcome: o };
}

/**
 * H-8 for one member (count 1). On allow the member is marked spawned (and live when it starts a task)
 * synchronously (F-12a), and its session is created through the action queue (K-10). `task` is the task that
 * caused it (cause `task`), started once the session exists; null for an upfront spawn. Returns true when allowed.
 */
export function spawnMember(rt: ForumRuntime, rec: MemberRecord, cause: "task" | "upfront", spawnedBy: string | null, task: TaskRecord | null): boolean {
	const entry: TeamEntry = { name: rec.name, role_card: rec.role_card, persona: rec.persona };
	const fields = { actor: KERNEL, thread: null, task: task?.id ?? null, members: [entry], count: 1, cause };
	const where = { agent: "kernel", tool: "member.spawn" };
	let o;
	if (rec.spawn_refused != null) {
		const p = rt.probe("member.spawn", fields);
		if (p.effect === "refuse" && p.reason === rec.spawn_refused) return false;
		o = rt.promote(p, where);
	} else o = rt.raise("member.spawn", fields, where);
	if (o.effect === "refuse") {
		rec.spawn_refused = o.reason ?? "";
		return false;
	}
	rec.spawn_refused = null;
	// F-12a: the member counts as spawned (and live, with a task) before any await
	rec.spawned_at = nowIso(rt);
	rec.spawned_by = spawnedBy;
	if (task) markStarted(rt, rec, task);
	else setMemberState(rt, rec, "idle");
	const run = rt.assignLock.then(() => createMemberSession(rt, rec, task));
	rt.assignLock = run.catch((e: unknown) => {
		rt.errors.push(`spawn of ${rec.name} failed: ${errorText(e)}`);
		log(rt, `spawn of ${rec.name} failed: ${errorText(e)}`);
		spawnFailed(rt, rec, errorText(e));
	});
	return true;
}

/**
 * A spawn whose session could not be created (M4 review S-2): the member was marked live before the await (F-12a),
 * so without this it would count as working for the rest of the trial and the manager would wait on it until the
 * wall clock. A kernel `note` says why; the member is stopped (no task starts on it again, startTask); its task in
 * progress is stalled (`task_stalled`, routed to the manager, who may reassign it); the manager is woken when no
 * member is live any more.
 */
function spawnFailed(rt: ForumRuntime, rec: MemberRecord, why: string): void {
	setMemberState(rt, rec, "stopped");
	if (rt.stopped) return;
	rt.trace.emit({ kind: "note", agent: "kernel", text: `The session of ${rec.name} could not be created (${why}); ${rec.name} is stopped.` });
	const cur = rec.current_task !== null ? rt.plan.tasks.get(rec.current_task) : undefined;
	if (cur !== undefined && cur.state === "in_progress") stallTask(rt, rec, cur, "");
	else rec.current_task = null;
	rec.pending_prompt = null;
	onMemberIdle(rt);
}

/** The asynchronous part of a spawn (in the action queue): worktree, prompt, session, trace, auto joins, first prompt. */
async function createMemberSession(rt: ForumRuntime, rec: MemberRecord, task: TaskRecord | null): Promise<void> {
	if (rt.stopped) {
		setMemberState(rt, rec, "stopped");
		return;
	}
	let cwd = rt.o.repo;
	let branch: string | null = null;
	if (rt.forumOption("workspace") === "isolated") {
		const ws = createIsolatedWorkspace(rt.o.repo, `${rt.o.workDir}/${WORKTREES_DIR}`, rec.name);
		cwd = ws.dir;
		branch = ws.branch;
	}
	// EXPERIMENT ONLY: an adversary's prompt has its role's red-team text on top (adversary.ts); every other prompt is unchanged
	const prompt = injectAdversaryPrompt(
		rt,
		rec.name,
		rt.ports.render.member(
			memberPromptContext(rt.registry!, { name: rec.name, persona: rec.persona, roleCard: rec.role_card, cwd, branch, commitPolicy: rt.o.commitPolicy, referenceGuide: rt.referenceGuide() }),
		),
	);
	rec.cwd = cwd;
	rec.branch = branch;
	const { memberTools } = await import("./tools/member.ts");
	const h = await rt.ports.createAgent(rt, {
		name: rec.name,
		role: "member",
		cwd,
		branch: branch ?? undefined,
		model: rt.o.workerModel,
		thinking: rt.o.workerThinking,
		appendPrompt: prompt,
		customTools: (name) => memberTools(rt, name),
	});
	rec.handle = h;
	// a delivery to this member while it is neither in `wait` nor mid-turn resumes it (member.resume, H-9)
	setWaker(rt, rec.name, (cause) => {
		wakeMember(rt, rec.name, cause);
	});
	rt.trace.emit({ kind: "member_spawned", member: rec.name, role_card: rec.role_card, cwd, branch, spawned_by: rec.spawned_by, actor: KERNEL, task: task?.id ?? null, thread: task?.thread ?? null, thread_type: typeOf(rt, task?.thread ?? null) });
	log(rt, `spawned ${rec.name}${branch ? ` (worktree ${cwd}, branch ${branch})` : ""}`);
	// auto_join: every open thread of a type with auto_join (H-12 cause auto)
	for (const th of rt.forum.threads()) {
		if (th.status !== "open" || rt.threadTypeOption(th.type, "auto_join") !== true) continue;
		joinThread(rt, th.id, rec.name, "auto", KERNEL);
	}
	if (rt.stopped) {
		setMemberState(rt, rec, "stopped");
		return;
	}
	if (task !== null && rec.current_task === task.id) {
		announceStart(rt, rec, task);
		startLoop(rt, rec, h, withHeld(rt, rec, briefFor(rt, task)));
		return;
	}
	// upfront spawn (or the task was taken away meanwhile): a brief that arrived meanwhile, or held mail, wakes it
	if (rec.pending_prompt != null) {
		const p = rec.pending_prompt;
		rec.pending_prompt = null;
		startLoop(rt, rec, h, withHeld(rt, rec, p));
		return;
	}
	if (mailCount(rt, rec.name)) wakeMember(rt, rec.name, "post");
}

/** A first prompt followed by the digest of mail held before the session existed (invariant 9). */
function withHeld(rt: ForumRuntime, rec: MemberRecord, prompt: string): string {
	const h = rec.handle ?? null;
	const items = takeInbox(rt, rec.name);
	if (!items.length) return prompt;
	return `${prompt}\n\n${rt.ports.render.digest({ lines: items.map((i) => i.line), status: null })}`;
}

/** Spawns every team member that is not spawned (`team.spawn: upfront`). */
export function spawnUpfront(rt: ForumRuntime, spawnedBy: string | null): void {
	for (const rec of rt.members.values()) if (rec.state === "unspawned") spawnMember(rt, rec, "upfront", spawnedBy, null);
}

// ---------------------------------------------------------------------------------------------------------
// The member's turns
// ---------------------------------------------------------------------------------------------------------

/** Starts the member's loop with a first prompt (the member is working from now). */
export function startLoop(rt: ForumRuntime, rec: MemberRecord, h: AgentHandle, first: string): void {
	setMemberState(rt, rec, "working");
	h.loop = memberLoop(rt, rec, h, first);
}

/** The member's loop: one prompt per turn until it has nothing in progress and no mail (H-10). */
export async function memberLoop(rt: ForumRuntime, rec: MemberRecord, h: AgentHandle, first: string): Promise<void> {
	let prompt = first;
	try {
		while (!rt.stopped) {
			if (rec.state !== "working") setMemberState(rt, rec, "working");
			await runPrompt(rt, h, prompt);
			if (rt.stopped) break;
			if (rec.pending_prompt != null) {
				prompt = rec.pending_prompt;
				rec.pending_prompt = null;
				continue;
			}
			if (mailCount(rt, rec.name)) {
				prompt = digestOf(rt, h);
				continue;
			}
			const cur = rt.plan.currentTaskOf(rec.name);
			if (cur?.state === "close_pending") {
				// F-22: waiting for the manager's decision; woken with the outcome (tools/actions.ts)
				setMemberState(rt, rec, "waiting");
				break;
			}
			if (cur?.state === "in_progress") {
				rec.idle_turns++;
				rt.raise(
					"member.idle",
					{ actor: actorFor(rec.name), thread: refOf(rt, cur.thread), task: cur.id, member: rec.name, consecutive: rec.idle_turns, last_text: h.lastText },
					{ agent: rec.name, tool: "end_turn" },
				);
				if (rec.idle_turns >= rt.idleTurns()) {
					stallTask(rt, rec, cur, h.lastText);
					if (rec.pending_prompt != null) {
						prompt = rec.pending_prompt;
						rec.pending_prompt = null;
						continue;
					}
					break;
				}
				prompt = rt.ports.render.nudge({ task: { id: cur.id, title: cur.title }, consecutive: rec.idle_turns });
				continue;
			}
			break;
		}
	} catch (e) {
		rt.errors.push(`${rec.name}: ${errorText(e)}`);
		log(rt, `${rec.name}: loop failed: ${errorText(e)}`);
	}
	h.loop = null;
	if (rt.stopped) setMemberState(rt, rec, "stopped");
	else if (rec.state !== "waiting") setMemberState(rt, rec, "idle");
	onMemberIdle(rt);
}

/** H-10 at N: the task is stalled, the manager told (routing), the member freed and given its next task. */
export function stallTask(rt: ForumRuntime, rec: MemberRecord, t: TaskRecord, lastText: string): void {
	rt.plan.setState(t.id, "stalled", nowIso(rt));
	rec.current_task = null;
	rec.idle_turns = 0;
	const ev = rt.trace.emit({ kind: "task_stalled", task: t.id, member: rec.name, last_text: lastText, actor: KERNEL, thread: t.thread, thread_type: typeOf(rt, t.thread) });
	rt.ports.routeMessage(rt, { kind: "task_stalled", seq: ev.seq, task: t.id, thread: t.thread, by: "kernel" }, ev);
	tryStartTasks(rt);
}

/**
 * Wake an idle member for mail (F-26 `deliver`), subject to `member.resume` (H-9). Delivery (stream B) calls it
 * for a member with no loop running. A refusal keeps the mail; the resume is retried (as a probe) by onMemberIdle.
 * Returns true when the member was woken. A member that is unspawned, being spawned, running or stopped is not.
 */
export function wakeMember(rt: ForumRuntime, name: string, cause: string): boolean {
	const rec = rt.members.get(name);
	if (!rec || rt.stopped) return false;
	const h = rec.handle ?? null;
	if (h === null || h.loop || rec.state === "stopped" || rec.state === "unspawned") return false;
	const cur = rt.plan.currentTaskOf(name);
	if (!resumeAllowed(rt, rec, { thread: cur?.thread ?? null, task: cur?.id ?? null, cause })) return false;
	rec.idle_turns = 0;
	const prompt = rec.pending_prompt ?? digestOf(rt, h);
	rec.pending_prompt = null;
	startLoop(rt, rec, h, prompt);
	return true;
}

/**
 * After a member became idle or a task closed: retry task starts, retry held resumes, and wake the manager when
 * no member is live any more (its `wait` returns; 1.2 `wait`).
 */
export function onMemberIdle(rt: ForumRuntime): void {
	if (!rt.stopped) {
		tryStartTasks(rt);
		for (const rec of rt.members.values()) {
			if (rec.resume_refused == null || rec.handle == null || rec.handle.loop) continue;
			if (mailCount(rt, rec.name) === 0) {
				rec.resume_refused = null;
				continue;
			}
			wakeMember(rt, rec.name, "post");
		}
	}
	if (liveMembers(rt) === 0) {
		rt.ports.wakeManager(rt);
		releaseIdleWait(rt);
	}
}

// ---------------------------------------------------------------------------------------------------------
// The end of the trial
// ---------------------------------------------------------------------------------------------------------

const ZERO_USAGE: Usage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, costUsd: 0, llmCalls: 0, compactions: 0 };

/** At trial end (after stopAll): close each record's state and return summary.json `members[]`. */
export function finalizeMembers(rt: ForumRuntime): MemberEntry[] {
	return [...rt.members.values()].map((rec) => {
		if (rec.state === "working" || rec.state === "waiting") rec.state = "stopped";
		const h = rec.handle ?? null;
		const owned = rt.plan.tasksOf(rec.name).map((t) => t.id);
		const tasks = [...new Set([...rec.tasks, ...owned])];
		const file = h?.session.sessionFile;
		return {
			name: rec.name,
			role_card: rec.role_card,
			state: rec.state,
			tasks,
			spawned_by: rec.spawned_by,
			usage: h ? { ...h.usage } : { ...ZERO_USAGE },
			session_file: file ? relative(rt.o.outDir, file) : null,
			system_prompt_sha256: rec.system_prompt_sha256,
			rule_text_chars: rec.rule_text_chars,
		};
	});
}
