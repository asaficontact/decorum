// Trial limits: dollars and the wall clock (02-architecture.md K-3). They are enforced here, not by rule files:
// before every tool call, after every model response and compaction, and by the wall timer. Also the trial's
// state they are checked against, and stopping the trial (moved from runtime.ts). From M4 (stream D) forum mode's
// limits come from the loaded version's `limits` (trialLimits), and a stop for a limit is a schema 2 `limit_stop`
// event named `limits.*` (TR-4 table); the comparison modes keep their `budget.*` refusal rows (K-6).

import { liveWorkers } from "./agents.ts";
import { limitName, log, traceV2, trialLimits } from "./trace.ts";
import type { ForumRuntime } from "./trial.ts";

/** The two trial limits (K-3): dollars and the wall clock; null is no limit. */
export interface Limits {
	readonly usd_per_trial: number | null;
	readonly wall_clock_sec: number | null;
}

/** Where checkBudget reads the limits: a legacy Rulebook (`budget`), a RulebookView (`limits`), or limitsOf(rt). */
export type LimitSource = { readonly budget: Limits } | { readonly limits: Limits };

export type Decision = { ok: true } | { ok: false; rule: string; reason: string; terminate: boolean };

export const OK: Decision = { ok: true };

export interface TrialState {
	costUsd: number;
	startedAtMs: number;
	nowMs: number;
	liveWorkers: number;
	totalWorkers: number;
}

/** The trial's effective limits (trace.ts trialLimits: the version's in forum v2, the legacy rulebook's otherwise). */
export function limitsOf(rt: ForumRuntime): { readonly limits: Limits } {
	return { limits: trialLimits(rt) };
}

/**
 * Budget: dollars and wall clock. Checked before every tool call and after every model response. The decision's
 * `rule` is `budget.*` (the comparison modes' refusal rows); forum mode's trace renames it to `limits.*` (stop).
 */
export function checkBudget(rb: LimitSource, s: TrialState): Decision {
	const { usd_per_trial, wall_clock_sec } = "limits" in rb ? rb.limits : rb.budget;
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
	const wall = trialLimits(rt).wall_clock_sec;
	if (wall !== null) {
		rt.wallTimer = rt.scheduler.setTimeout(() => {
			const d = checkBudget(limitsOf(rt), state(rt));
			stop(rt, d.ok ? "budget.wall_clock_sec" : d.rule, d.ok ? `Wall clock of ${wall} s reached.` : d.reason);
		}, wall * 1000);
	}
}

/** The normal ends of a trial (no trace row): the lead agent ended it. */
const NORMAL_ENDS: readonly string[] = ["authority_done", "manager_done"];

/**
 * Stop the trial. A stop that is not the normal end leaves a row: in the comparison modes (and base-0 forum mode)
 * today's refusal row; in schema 2 a `limit_stop` for a limit (`limits.*`), a kernel `note` for anything else
 * (`signal`, `manager_wake_limit`, ...). `rt.stopped` keeps the name given (trace.ts forumEndReason maps it).
 */
export function stop(rt: ForumRuntime, rule: string, reason: string, agent = "runtime", tool = "*"): void {
	if (rt.stopped) return;
	rt.stopped = rule;
	rt.stopReason = reason;
	if (!NORMAL_ENDS.includes(rule)) {
		// mode branch (W4.19): the comparison modes log to the frozen legacy trace
		if (rt.legacy !== null) rt.legacy.refusal(agent, tool, rule, reason);
		else if (traceV2(rt)) {
			const limit = limitName(rule);
			if (limit.startsWith("limits.")) rt.trace.emit({ kind: "limit_stop", limit, reason });
			else rt.trace.emit({ kind: "note", agent: "kernel", text: `stopping: ${rule}: ${reason}` });
		} else rt.forum.refusal(agent, tool, rule, reason);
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
	if (!rt.stopped) stop(rt, traceV2(rt) ? "manager_done" : "authority_done", reason);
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
		} else if (!traceV2(rt) && rt.forum.assignmentOf(a.name)) {
			// base-0 forum mode only; in schema 2 member_loop.ts finalizeMembers closes the members (stream C)
			a.finished = true;
			rt.forum.finish(a.name, "stopped", `(stopped: ${reason}) ${a.lastText}`.trim());
		}
	}
}
