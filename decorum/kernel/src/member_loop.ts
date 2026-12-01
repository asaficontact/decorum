// A worker's lifecycle: its turns, nudges when it stops without finish(), and resuming a finished worker when a post
// wakes it and a slot is free (02-architecture.md section 2; moved from runtime.ts unchanged).

import type { AgentHandle } from "./agents.ts";
import { liveWorkers, runPrompt } from "./agents.ts";
import { drain, wakesFinished } from "./delivery.ts";
import { checkResume } from "./enforce.ts";
import { state } from "./limits.ts";
import { AUTHORITY, digest, WORKER_NUDGE } from "./prompts.ts";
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

/** A finished worker that receives a post in its thread goes back to work, if a slot is free. */
export function revive(rt: ForumRuntime, w: AgentHandle): void {
	const d = checkResume(rt.rulebook, state(rt));
	if (!d.ok) {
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
			if (w.role === "worker" && w.finished && !w.loop && w.inbox.some((e) => wakesFinished(rt, w, e)) && checkResume(rt.rulebook, state(rt)).ok) revive(rt, w);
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
