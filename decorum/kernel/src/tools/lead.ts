// The lead's two team tools in lead mode (Evolver_prompt PLAN 2.3): spawn_subagent and message_subagent. Thin pi
// wrappers over modes/lead.ts, which checks the caps synchronously before its first await (pi runs sibling tool calls
// of one assistant message concurrently) and runs the subagent to the end of its turn. A refusal, a failed or stopped
// subagent is the tool's error (a thrown Error). Lead mode raises no hook (K-6).

import { defineTool } from "@earendil-works/pi-coding-agent";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import type { LeadTeam } from "../modes/lead.ts";
import { messageSubagent, spawnSubagent } from "../modes/lead.ts";
import type { ForumRuntime } from "../trial.ts";
import { text } from "./shared.ts";

/** The lead's custom tools. */
export function leadTools(rt: ForumRuntime, team: LeadTeam, _agent: string): ToolDefinition[] {
	const roles = [...team.roleCards.keys()];
	const spawn = defineTool({
		name: "spawn_subagent",
		label: "Spawn subagent",
		description:
			"Start a subagent on a task and wait for its final report. Fresh by default (it knows only the task); with fork, it starts from a copy of that session's conversation (\"lead\" or a subagent's name). Several calls in one response run in parallel.",
		parameters: Type.Object({
			task: Type.String({ description: "What the subagent should do and report back. A fresh subagent knows nothing else." }),
			role: Type.Optional(Type.String({ description: roles.length ? `A role: ${roles.join(", ")}.` : "No roles in this version; leave it out." })),
			fork: Type.Optional(Type.String({ description: 'Start from a copy of this session: "lead" or an existing subagent name (sub-1, ...).' })),
		}),
		execute: async (_callId: string, p: { task?: unknown; role?: unknown; fork?: unknown }) => text(await spawnSubagent(rt, team, p)),
	} as any) as unknown as ToolDefinition;
	const message = defineTool({
		name: "message_subagent",
		label: "Message subagent",
		description: "Send a follow-up to a subagent that has finished: its session continues with everything it already knows. Returns its new report.",
		parameters: Type.Object({
			name: Type.String({ description: "The subagent's name, e.g. sub-1." }),
			message: Type.String({ description: "The follow-up." }),
		}),
		execute: async (_callId: string, p: { name?: unknown; message?: unknown }) => text(await messageSubagent(rt, team, p)),
	} as any) as unknown as ToolDefinition;
	return [spawn, message];
}
