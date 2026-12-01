// The authority's wake loop: prompt it, and when it ends its turn either end the trial or wait for mail and wake it
// with a digest (02-architecture.md section 2; moved from runtime.ts unchanged).

import type { AgentHandle } from "./agents.ts";
import { liveWorkers, runPrompt, workerStatusLine } from "./agents.ts";
import { drain } from "./delivery.ts";
import { actorOf } from "./hooks.ts";
import { AUTHORITY, digest } from "./prompts.ts";
import type { ForumRuntime } from "./trial.ts";

export async function authorityLoop(rt: ForumRuntime, m: AgentHandle): Promise<string> {
	let prompt = rt.o.instruction;
	for (;;) {
		await runPrompt(rt, m, prompt);
		if (rt.stopped) return rt.stopped;
		if (rt.o.mode === "single") return "authority_done";
		if (m.inbox.length === 0 && liveWorkers(rt) === 0) {
			// trial.end (H-2): evaluate, then the wake limit, then record, as before the hook bus.
			const bus = rt.bus();
			const at = { agent: AUTHORITY, tool: "end_turn" };
			const d = bus.evaluate("trial.end", { actor: actorOf(AUTHORITY), thread: null, task: null, open_tasks: [] });
			if (d.effect !== "refuse") {
				bus.record(d, at);
				return "authority_done";
			}
			if (rt.authorityWakes >= rt.o.maxAuthorityWakes) {
				bus.record(d, at, { decision: false });
				return "authority_wake_limit";
			}
			// it ended its turn with too small a team: send it back with the reason, and leave a row
			bus.record(d, at);
			rt.authorityWakes++;
			prompt = `[rulebook] ${d.reason}`;
			continue;
		}
		if (rt.authorityWakes >= rt.o.maxAuthorityWakes) {
			rt.forum.note("runtime", `The authority was woken ${rt.authorityWakes} times; the limit is ${rt.o.maxAuthorityWakes}. Ending the trial.`);
			return "authority_wake_limit";
		}
		if (m.inbox.length === 0) await untilAuthorityHasMail(rt);
		if (rt.stopped) return rt.stopped;
		rt.authorityWakes++;
		prompt = digest(drain(rt, m), workerStatusLine(rt));
	}
}

export function untilAuthorityHasMail(rt: ForumRuntime): Promise<void> {
	return new Promise((resolve) => {
		const m = rt.agents.get(AUTHORITY)!;
		if (m.inbox.length || liveWorkers(rt) === 0 || rt.stopped) return resolve();
		rt.authorityWake = () => {
			rt.authorityWake = null;
			resolve();
		};
	});
}
