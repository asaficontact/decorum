// A worker's forum tools (tools/shared.ts has the thread tools every agent gets).

import { defineTool } from "@earendil-works/pi-coding-agent";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { actorOf, threadRef } from "../hooks.ts";
import { workspaceOption } from "../options.ts";
import type { ForumRuntime } from "../trial.ts";
import { commitAll } from "../workspace.ts";
import type { ForumHost } from "./shared.ts";
import { text, threadTools, throwIfRefused } from "./shared.ts";

export function workerTools(host: ForumHost, agent: string): ToolDefinition[] {
	// T-4: `evidence` is optional whatever the rulebook says; under `closing: evidence` the rule refuses a finish
	// without it (task.close).
	const finish = defineTool({
		name: "finish",
		label: "Finish",
		description: "End your assignment and report to the authority.",
		parameters: Type.Object({
			summary: Type.String({ description: "What you did, what is left, anything the authority must know" }),
			evidence: Type.Optional(Type.String({ description: "Commands you ran to check the work and what they printed" })),
		}),
		execute: async (_id, p) => {
			const evidence = (p as { evidence?: string }).evidence;
			const thread = host.forum.assignmentOf(agent)?.thread;
			throwIfRefused(
				host.raise(
					"task.close",
					{ actor: actorOf(agent), thread: thread === undefined ? null : threadRef(thread), task: null, summary: p.summary, evidence: evidence ?? null, owner: agent },
					{ agent, tool: "finish" },
				),
			);
			return text(host.finishWorker(agent, p.summary, evidence));
		},
	});
	return [...threadTools(host, agent), finish as unknown as ToolDefinition];
}

// ---------- what the runtime does for these tools (ForumHost; moved from runtime.ts unchanged) ----------

export function finishWorker(rt: ForumRuntime, agent: string, summary: string, evidence: string | undefined): string {
	const w = rt.agents.get(agent)!;
	if (w.finished) return "You have already finished; the authority has your report. End your turn now.";
	let note = "";
	if (workspaceOption(rt.rulebook) === "isolated") {
		const c = commitAll(w.cwd, `${agent}: ${summary.split("\n")[0]!.slice(0, 72)}`);
		note = c.committed ? ` Your uncommitted changes were committed on ${w.branch}.` : "";
	}
	rt.forum.finish(agent, "finished", summary, evidence);
	w.finished = true;
	return `Finished; the authority has your report.${note} End your turn now.`;
}
