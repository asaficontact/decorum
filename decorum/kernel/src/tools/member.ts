// A worker's forum tools (tools/shared.ts has the thread tools every agent gets).

import { defineTool } from "@earendil-works/pi-coding-agent";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { checkFinish } from "../enforce.ts";
import type { ForumHost } from "./shared.ts";
import { guard, text, threadTools } from "./shared.ts";

export function workerTools(host: ForumHost, agent: string): ToolDefinition[] {
	const evidenceRequired = host.rulebook.closing === "evidence";
	const finish = defineTool({
		name: "finish",
		label: "Finish",
		description: "End your assignment and report to the authority.",
		parameters: Type.Object({
			summary: Type.String({ description: "What you did, what is left, anything the authority must know" }),
			evidence: evidenceRequired
				? Type.String({ description: "Commands you ran to check the work and what they printed" })
				: Type.Optional(Type.String({ description: "Commands you ran to check the work and what they printed" })),
		}),
		execute: async (_id, p) => {
			const evidence = (p as { evidence?: string }).evidence;
			guard(host, agent, "finish", checkFinish(host.rulebook, evidence));
			return text(host.finishWorker(agent, p.summary, evidence));
		},
	});
	return [...threadTools(host, agent), finish as unknown as ToolDefinition];
}
