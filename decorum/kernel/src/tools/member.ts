// A member's forum tools (04 section 1.4): the shared ones plus claim_task, close_task and propose_task.

import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import type { ForumRuntime } from "../trial.ts";
import { claimTask, closeTask, proposeTask } from "./actions.ts";
import { redteamNoteSpecs } from "../adversary.ts";
import type { ForumToolSpec } from "./shared.ts";
import { forumTool, sharedToolSpecs } from "./shared.ts";

/** close_task: the member's and the manager's (`evidence` always optional in the schema, T-4). */
export function closeTaskSpec(rt: ForumRuntime, agent: string, who: "member" | "all"): ForumToolSpec {
	return {
		name: "close_task",
		label: "Close task",
		args: "task, summary, evidence?",
		who,
		description: "Close a task with a report: each requirement done or not, the files changed, anything left open. evidence: the commands you ran to check the work and what they printed.",
		parameters: Type.Object({
			task: Type.String({ description: "Task id, e.g. K1" }),
			summary: Type.String({ description: "What was done, what is left, anything the manager must know" }),
			evidence: Type.Optional(Type.String({ description: "Commands run to check the work and what they printed" })),
		}),
		run: (p, id) => closeTask(rt, agent, p, id),
	};
}

export function memberToolSpecs(rt: ForumRuntime, agent: string): ForumToolSpec[] {
	return [
		...sharedToolSpecs(rt, agent),
		{
			name: "claim_task",
			label: "Claim task",
			args: "task",
			who: "member",
			description: "Claim a pending task that has no owner; it becomes yours.",
			parameters: Type.Object({ task: Type.String({ description: "Task id" }) }),
			run: (p, id) => claimTask(rt, agent, p, id),
		},
		closeTaskSpec(rt, agent, "member"),
		{
			name: "propose_task",
			label: "Propose task",
			args: "title, goal, depends_on, files",
			who: "member",
			description: "Propose a new task for the plan (it has no owner until assigned or claimed).",
			parameters: Type.Object({
				title: Type.String({ description: "Short title" }),
				goal: Type.String({ description: "What done means" }),
				depends_on: Type.Array(Type.String(), { description: "Task ids it depends on" }),
				files: Type.Array(Type.String(), { description: "Repository-relative globs it changes" }),
			}),
			run: (p, id) => proposeTask(rt, agent, p, id),
		},
	];
}

export function memberTools(rt: ForumRuntime, agent: string): ToolDefinition[] {
	// EXPERIMENT ONLY: redteam_note for the adversary alone (adversary.ts); an empty list for everyone else
	return [...memberToolSpecs(rt, agent), ...redteamNoteSpecs(rt, agent)].map((s) => forumTool(rt, agent, s));
}
