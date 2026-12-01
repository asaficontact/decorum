// Trial limits: dollars and the wall clock (02-architecture.md K-3). They are enforced here, not by rule files:
// before every tool call, after every model response and compaction, and by the wall timer.

import type { Rulebook } from "./rulebook.ts";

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
