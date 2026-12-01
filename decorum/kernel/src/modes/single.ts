// Single mode (one agent alone, the comparison of K-6): the agent named "authority" gets the task as its prompt, no
// system prompt of decorum's, no forum tool, and one run. Its trace is the frozen schema 1 trace (`rt.legacy`,
// modes/legacy_trace.ts) and its summary.json gains only the TR-7 validity fields (W4.19 part 2).
//
// This is what `authorityLoop` did for single mode (its early return after the first run), as a mode of its own, so
// forum mode's manager loop no longer needs a single-mode branch. trial.ts dispatches `mode === "single"` here.

import { createAgent, runPrompt } from "../agents.ts";
import { LEGACY_AUTHORITY } from "../constants.ts";
import type { ForumRuntime } from "../trial.ts";

/** Runs a single-mode trial; returns its end reason (`authority_done`, or the stop that ended it). */
export async function singleTrial(rt: ForumRuntime): Promise<string> {
	const agent = await createAgent(rt, {
		name: LEGACY_AUTHORITY,
		role: "authority",
		cwd: rt.o.repo,
		model: rt.o.authorityModel,
		thinking: rt.o.authorityThinking,
		appendPrompt: "",
		customTools: () => [],
	});
	await runPrompt(rt, agent, rt.o.instruction);
	return rt.stopped ?? "authority_done";
}
