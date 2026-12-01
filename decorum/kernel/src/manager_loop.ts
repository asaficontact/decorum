// The authority's wake loop: prompt it, and when it ends its turn either end the trial or wait for mail and wake it
// with a digest (02-architecture.md section 2; moved from runtime.ts unchanged).

import type { AgentHandle } from "./agents.ts";
import { liveWorkers, runPrompt, workerStatusLine } from "./agents.ts";
import { drain } from "./delivery.ts";
import { checkFinishTrial } from "./enforce.ts";
import { state } from "./limits.ts";
import { AUTHORITY, digest } from "./prompts.ts";
import type { ForumRuntime } from "./trial.ts";

export async function authorityLoop(rt: ForumRuntime, m: AgentHandle): Promise<string> {
	let prompt = rt.o.instruction;
	for (;;) {
		await runPrompt(rt, m, prompt);
		if (rt.stopped) return rt.stopped;
		if (rt.o.mode === "single") return "authority_done";
		if (m.inbox.length === 0 && liveWorkers(rt) === 0) {
			const d = checkFinishTrial(rt.rulebook, state(rt));
			if (d.ok) return "authority_done";
			if (rt.authorityWakes >= rt.o.maxAuthorityWakes) return "authority_wake_limit";
			// it ended its turn with too small a team: send it back with the reason, and leave a row
			rt.forum.refusal(AUTHORITY, "end_turn", d.rule, d.reason);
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
