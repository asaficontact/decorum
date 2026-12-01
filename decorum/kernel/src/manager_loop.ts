// The lead agent's wake loop (02 section 2): prompt it, and when it ends its turn either end the trial or wait for
// mail and wake it with a digest.
//
// - managerLoop: forum mode v2 (M4). When the manager ends its turn with an empty inbox and no member working or
//   waiting, `trial.end` (H-2) is evaluated; refused, the kernel first checks the wake limit
//   (MANAGER_WAKES_MAX), then records the decision with pseudo-tool `end_turn`, counts one wake and re-prompts the
//   manager with `manager_sent_back.md.j2`.
// - authorityLoop: single mode only (the comparison modes are frozen, K-6): one prompt, then the trial ends.

import type { AgentHandle } from "./agents.ts";
import { runPrompt } from "./agents.ts";
import { MANAGER } from "./constants.ts";
import { actorFor, digestOf, inboxOf, liveMembers, memberStatusLine } from "./member_loop.ts";
import type { ForumRuntime } from "./trial.ts";

/** Single mode's loop (frozen): the agent runs its one prompt. */
export async function authorityLoop(rt: ForumRuntime, m: AgentHandle): Promise<string> {
	await runPrompt(rt, m, rt.o.instruction);
	if (rt.stopped) return rt.stopped;
	return "authority_done";
}

/** Forum mode's manager loop. Returns the end reason: `manager_done`, `manager_wake_limit`, or the stop rule. */
export async function managerLoop(rt: ForumRuntime, m: AgentHandle): Promise<string> {
	let prompt = rt.o.instruction;
	for (;;) {
		await runPrompt(rt, m, prompt);
		if (rt.stopped) return rt.stopped;
		if (inboxOf(m).length === 0 && liveMembers(rt) === 0) {
			// trial.end (H-2): evaluate, then the wake limit, then record.
			const bus = rt.bus();
			const at = { agent: MANAGER, tool: "end_turn" };
			const d = bus.evaluate("trial.end", { actor: actorFor(MANAGER), thread: null, task: null, open_tasks: rt.plan.openTasks() });
			if (d.effect !== "refuse") {
				bus.record(d, at);
				return "manager_done";
			}
			if (rt.authorityWakes >= rt.o.maxAuthorityWakes) {
				bus.record(d, at, { decision: false });
				return "manager_wake_limit";
			}
			bus.record(d, at);
			rt.authorityWakes++;
			prompt = rt.ports.render.managerSentBack({ reason: rt.ports.render.refusal({ rule: d.rule ?? "", reason: d.reason ?? "" }) });
			continue;
		}
		if (rt.authorityWakes >= rt.o.maxAuthorityWakes) {
			rt.trace.emit({ kind: "note", agent: "kernel", text: `The manager was woken ${rt.authorityWakes} times; the limit is ${rt.o.maxAuthorityWakes}. Ending the trial.` });
			return "manager_wake_limit";
		}
		if (inboxOf(m).length === 0) await untilManagerHasMail(rt);
		if (rt.stopped) return rt.stopped;
		rt.authorityWakes++;
		prompt = inboxOf(m).length ? digestOf(rt, m) : rt.ports.render.digest({ lines: [], status: memberStatusLine(rt) });
	}
}

/** Resolves when the manager has mail, no member is live any more, or the trial stops (delivery calls rt.authorityWake). */
export function untilManagerHasMail(rt: ForumRuntime): Promise<void> {
	return new Promise((resolve) => {
		const m = rt.agents.get(MANAGER)!;
		if (inboxOf(m).length || liveMembers(rt) === 0 || rt.stopped) return resolve();
		rt.authorityWake = () => {
			rt.authorityWake = null;
			resolve();
		};
	});
}
