// The manager's forum tools (04 section 1.3): the shared ones plus submit_plan, amend_plan, assign_task,
// reopen_task, close_thread, decide, close_task, and merge_member under `workspace: isolated` (T-1's exception).
// assign_workers and finish are gone (T-5).

import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import type { ForumRuntime } from "../trial.ts";
import { amendPlan, assignTask, closeThread, decide, mergeMember, reopenTask, submitPlan } from "./actions.ts";
import { closeTaskSpec } from "./member.ts";
import type { ForumToolSpec } from "./shared.ts";
import { forumTool, sharedToolSpecs } from "./shared.ts";

const Str = (description: string) => Type.String({ description });
const Strs = (description: string) => Type.Array(Type.String(), { description });

const TaskSchema = Type.Object({
	title: Str("Short title"),
	goal: Str("What the task achieves and what done means"),
	instructions: Type.Optional(Str("The brief: requirements, what is known, files, how to verify, what to report")),
	owner: Type.Optional(Str("The member who owns it (a team name)")),
	collaborators: Type.Optional(Strs("Members joined to its thread")),
	depends_on: Type.Optional(Strs("Task ids (K1, K2, ... in list order) that must close first")),
	files: Type.Optional(Strs("Repository-relative globs the task changes")),
	labels: Type.Optional(Strs("Free tags rules may read")),
});

const TeamSchema = Type.Object({
	name: Type.Optional(Str("Member name (lowercase letters, digits, -); default m1, m2, ...")),
	role_card: Type.Optional(Str("A role card name")),
	persona: Type.Optional(Str("Who the member is; overrides the card's persona")),
});

export function managerToolSpecs(rt: ForumRuntime, agent: string): ForumToolSpec[] {
	const specs: ForumToolSpec[] = [
		...sharedToolSpecs(rt, agent),
		{
			name: "submit_plan",
			label: "Submit plan",
			args: "tasks[], team[], threads[]?",
			who: "manager",
			description: "Submit the plan once: tasks (ids K1..Kn in list order), the team, and optionally threads linked to tasks. Atomic: if anything is refused nothing is created.",
			parameters: Type.Object({
				tasks: Type.Array(TaskSchema),
				team: Type.Array(TeamSchema),
				threads: Type.Optional(Type.Array(Type.Object({ type: Str("Thread type"), title: Str("Title"), goal: Str("Goal"), tasks: Type.Optional(Strs("Task ids")) }))),
			}),
			run: (p, id) => submitPlan(rt, agent, p, id),
		},
		{
			name: "amend_plan",
			label: "Amend plan",
			args: "add_tasks, update_tasks, cancel_tasks, add_members",
			who: "manager",
			description: "Change the plan: each change is decided separately and the result lists each outcome.",
			parameters: Type.Object({
				add_tasks: Type.Optional(Type.Array(TaskSchema)),
				update_tasks: Type.Optional(
					Type.Array(
						Type.Object({
							id: Str("Task id"),
							title: Type.Optional(Type.String()),
							goal: Type.Optional(Type.String()),
							instructions: Type.Optional(Type.String()),
							collaborators: Type.Optional(Type.Array(Type.String())),
							depends_on: Type.Optional(Type.Array(Type.String())),
							files: Type.Optional(Type.Array(Type.String())),
							labels: Type.Optional(Type.Array(Type.String())),
						}),
					),
				),
				cancel_tasks: Type.Optional(Type.Array(Type.Object({ id: Str("Task id"), reason: Str("Why") }))),
				add_members: Type.Optional(Type.Array(TeamSchema)),
			}),
			run: (p, id) => amendPlan(rt, agent, p, id),
		},
		{
			name: "assign_task",
			label: "Assign task",
			args: "task, owner, collaborators?, instructions?",
			who: "manager",
			description: "Give a pending, stalled or in-progress task an owner (an in-progress task's old owner is told to stop).",
			parameters: Type.Object({
				task: Str("Task id"),
				owner: Str("Member name"),
				collaborators: Type.Optional(Strs("Members joined to its thread")),
				instructions: Type.Optional(Str("Replaces the task's instructions")),
			}),
			run: (p, id) => assignTask(rt, agent, p, id),
		},
		{
			name: "reopen_task",
			label: "Reopen task",
			args: "task, reason",
			who: "manager",
			description: "Send a closed or stalled task back to its owner with the exact gap.",
			parameters: Type.Object({ task: Str("Task id"), reason: Str("What is missing") }),
			run: (p, id) => reopenTask(rt, agent, p, id),
		},
		{
			name: "close_thread",
			label: "Close thread",
			args: "thread, summary",
			who: "manager",
			description: "Close a thread with a summary of its outcome. Its tasks are not closed.",
			parameters: Type.Object({ thread: Str("Thread id"), summary: Str("What was decided or done") }),
			run: (p, id) => closeThread(rt, agent, p, id),
		},
		{
			name: "decide",
			label: "Decide",
			args: "request, decision, note?",
			who: "manager",
			description: "Answer a request a rule sent you: approve or reject, with an optional note.",
			parameters: Type.Object({
				request: Str("Request id, e.g. R1"),
				decision: Type.Union([Type.Literal("approve"), Type.Literal("reject")]),
				note: Type.Optional(Str("Why")),
			}),
			run: (p) => decide(rt, agent, p),
		},
		closeTaskSpec(rt, agent, "all"),
	];
	if (rt.forumOption("workspace") === "isolated")
		specs.push({
			name: "merge_member",
			label: "Merge member",
			args: "member",
			who: "manager",
			description: "Merge a member's branch (decorum/<member>) into your checkout. On a conflict the merge is left in progress for you to resolve with git.",
			parameters: Type.Object({ member: Str("Member name") }),
			run: (p) => mergeMember(rt, agent, p),
		});
	return specs;
}

export function managerTools(rt: ForumRuntime, agent: string): ToolDefinition[] {
	return managerToolSpecs(rt, agent).map((s) => forumTool(rt, agent, s));
}
