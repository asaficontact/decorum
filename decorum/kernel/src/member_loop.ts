// A worker's lifecycle: its turns, nudges when it stops without finish(), and resuming a finished worker when a post
// wakes it and a slot is free (02-architecture.md section 2; moved from runtime.ts unchanged).

import type { IsoTime, MemberState } from "./api.ts";
import type { AgentHandle } from "./agents.ts";
import { liveWorkers, runPrompt } from "./agents.ts";
import { drain, wakesFinished } from "./delivery.ts";
import { KERNEL_ACTOR } from "./hooks.ts";
import type { Outcome } from "./hooks.ts";
import { AUTHORITY, digest, WORKER_NUDGE } from "./prompts.ts";
import type { MemberEntry } from "./trace.ts";
import type { ForumRuntime } from "./trial.ts";

export async function workerLoop(rt: ForumRuntime, w: AgentHandle, first: string): Promise<void> {
	let prompt = first;
	while (!rt.stopped) {
		await runPrompt(rt, w, prompt);
		if (rt.stopped || w.finished) break;
		if (w.inbox.length) {
			prompt = digest(drain(rt, w));
			continue;
		}
		if (w.nudges < rt.o.maxWorkerNudges) {
			w.nudges++;
			prompt = WORKER_NUDGE;
			continue;
		}
		w.finished = true;
		rt.forum.finish(w.name, "stopped", `(stopped without calling finish) ${w.lastText}`.trim());
		break;
	}
	w.loop = null;
	// A post that arrived after finish() but before the loop ended would otherwise wait forever.
	if (!rt.stopped && w.finished && w.inbox.some((e) => wakesFinished(rt, w, e))) revive(rt, w);
	else onWorkerIdle(rt);
}

/** member.resume as a probe (F-13a): may this finished worker resume now? Logs no decision (only its rule errors). */
export function probeResume(rt: ForumRuntime, w: AgentHandle): Outcome<"member.resume"> {
	return rt.bus().probe("member.resume", { actor: KERNEL_ACTOR, thread: null, task: null, member: w.name, cause: "post" });
}

/**
 * A finished worker that receives a post in its thread goes back to work, if a slot is free. `d` is the
 * member.resume outcome when the caller has already probed for this decision, so the rules are not evaluated
 * (and a failing rule's error not logged) twice.
 */
export function revive(rt: ForumRuntime, w: AgentHandle, d: Outcome<"member.resume"> = probeResume(rt, w)): void {
	if (d.effect === "refuse") {
		// The post stays in its inbox; onWorkerIdle resumes it when a slot frees.
		rt.forum.note("runtime", `${w.name} has new messages and will resume when a slot frees: ${d.reason}`);
		return;
	}
	w.finished = false;
	w.nudges = 0;
	rt.forum.reopenAssignment(w.name);
	w.loop = workerLoop(rt, w, digest(drain(rt, w)));
}

export function onWorkerIdle(rt: ForumRuntime): void {
	if (!rt.stopped) {
		for (const w of rt.agents.values()) {
			if (w.role !== "worker" || !w.finished || w.loop || !w.inbox.some((e) => wakesFinished(rt, w, e))) continue;
			const d = probeResume(rt, w);
			if (d.effect !== "refuse") revive(rt, w, d);
		}
	}
	if (liveWorkers(rt) > 0) return;
	const m = rt.agents.get(AUTHORITY);
	if (m?.waiting) {
		const resolve = m.waiting;
		m.waiting = null;
		resolve(drain(rt, m));
	}
	rt.authorityWake?.();
}

// =========================================================================================================
// Forum v2 members (M4 S0 stubs; stream C implements W4.10..W4.12). The functions above are today's (base-0)
// worker loop and go away when forum mode switches over.
// =========================================================================================================

/** One member as the kernel keeps it (ForumRuntime.members, by name; S-5 MemberView is derived from it). */
export interface MemberRecord {
	name: string;
	/** The role card's name (team/<name>.md), or null. */
	role_card: string | null;
	/** The plan's persona, else the card's body, else null. */
	persona: string | null;
	state: MemberState;
	/** Task ids in assignment order. */
	tasks: string[];
	current_task: string | null;
	tasks_done: string[];
	files_touched: string[];
	/** Who caused the spawn (the manager, or `kernel`), or null while unspawned. */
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
}

/** At trial end: stop what is still running, close each record's state, and return summary.json `members[]`. */
export function finalizeMembers(_rt: ForumRuntime): MemberEntry[] {
	throw new Error("not implemented (stream C)");
}
