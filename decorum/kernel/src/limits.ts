// Trial limits: dollars and the wall clock (02-architecture.md K-3). They are enforced here, not by rule files:
// before every tool call, after every model response and compaction, and by the wall timer. Also the trial's
// state they are checked against, and stopping the trial (moved from runtime.ts unchanged).

import { liveWorkers } from "./agents.ts";
import type { Rulebook } from "./rulebook.ts";
import { log } from "./trace.ts";
import type { ForumRuntime } from "./trial.ts";

export type Decision = { ok: true } | { ok: false; rule: string; reason: string; terminate: boolean };

export const OK: Decision = { ok: true };

export interface TrialState {
	costUsd: number;
	startedAtMs: number;
	nowMs: number;
	liveWorkers: number;
	totalWorkers: number;
}

/** Budget: dollars and wall clock. Checked before every tool call and after every model response. */
export function checkBudget(rb: Rulebook, s: TrialState): Decision {
	const { usd_per_trial, wall_clock_sec } = rb.budget;
	if (usd_per_trial !== null && s.costUsd >= usd_per_trial) {
		return { ok: false, rule: "budget.usd_per_trial", reason: `The trial has spent $${s.costUsd.toFixed(2)} of its $${usd_per_trial} budget; every agent is being stopped.`, terminate: true };
	}
	if (wall_clock_sec !== null && s.nowMs - s.startedAtMs >= wall_clock_sec * 1000) {
		return { ok: false, rule: "budget.wall_clock_sec", reason: `The trial has run ${Math.round((s.nowMs - s.startedAtMs) / 1000)} s of its ${wall_clock_sec} s limit; every agent is being stopped.`, terminate: true };
	}
	return OK;
}

export function state(rt: ForumRuntime): TrialState {
	let cost = 0;
	for (const a of rt.agents.values()) cost += a.usage.costUsd;
	return { costUsd: cost, startedAtMs: rt.startedAtMs, nowMs: rt.o.now(), liveWorkers: liveWorkers(rt), totalWorkers: rt.totalWorkers };
}

/** Start the wall timer: when the trial's wall clock is spent, every agent is stopped. */
export function startWallTimer(rt: ForumRuntime): void {
	const wall = rt.rulebook.budget.wall_clock_sec;
	if (wall !== null) {
		rt.wallTimer = rt.scheduler.setTimeout(() => {
			const d = checkBudget(rt.rulebook, state(rt));
			stop(rt, d.ok ? "budget.wall_clock_sec" : d.rule, d.ok ? `Wall clock of ${wall} s reached.` : d.reason);
		}, wall * 1000);
	}
}

/** Stop the trial. A stop for a rule (not the authority's normal end) leaves a refusal row in the forum. */
export function stop(rt: ForumRuntime, rule: string, reason: string, agent = "runtime", tool = "*"): void {
	if (rt.stopped) return;
	rt.stopped = rule;
	rt.stopReason = reason;
	if (rule !== "authority_done") {
		// mode branch (W4.19): the comparison modes log to the frozen legacy trace
		if (rt.legacy !== null) rt.legacy.refusal(agent, tool, rule, reason);
		else rt.forum.refusal(agent, tool, rule, reason);
	}
	log(rt, `stopping: ${rule}: ${reason}`);
	rt.abort.abort();
	for (const a of rt.agents.values()) {
		if (a.waiting) {
			const r = a.waiting;
			a.waiting = null;
			r([]);
		}
		// Abort only ends the active run; pi starts another for anything still queued, so empty the queue first.
		a.session.clearQueue();
		a.steered = [];
		if (a.running) a.session.abort().catch(() => undefined);
	}
	rt.authorityWake?.();
}

export async function stopAll(rt: ForumRuntime, reason: string): Promise<void> {
	// Mark the trial stopped before aborting, so no loop takes an abort as a cue for another prompt.
	if (!rt.stopped) stop(rt, "authority_done", reason);
	for (const a of rt.agents.values()) {
		if (a.running) await a.session.abort().catch(() => undefined);
	}
	await rt.assignLock;
	const loops = [...rt.agents.values()].map((a) => a.loop).filter((l): l is Promise<void> => l !== null);
	await Promise.allSettled(loops);
	for (const a of rt.agents.values()) {
		if (a.role === "authority" || a.role === "aggregator" || a.finished) continue;
		// mode branch (W4.19): the comparison modes log to the frozen legacy trace
		if (rt.legacy !== null) {
			if (rt.legacy.assignmentOf(a.name)) {
				a.finished = true;
				rt.legacy.finish(a.name, "stopped", `(stopped: ${reason}) ${a.lastText}`.trim());
			}
		} else if (rt.forum.assignmentOf(a.name)) {
			a.finished = true;
			rt.forum.finish(a.name, "stopped", `(stopped: ${reason}) ${a.lastText}`.trim());
		}
	}
}
