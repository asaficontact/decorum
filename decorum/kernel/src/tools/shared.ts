// The forum's pi tools (Forum v2, 04 section 1): the ones every agent has. tools/manager.ts and tools/member.ts hold
// the rest. Each tool is a thin wrapper over tools/actions.ts: the action raises its hook(s) and acts; a rule
// refusal comes back as the tool's error (`Refused by the rulebook (<key>): ...`), and any other tool error is also
// logged as a `note` (T-3, TR-4). Parameter schemas are fixed whatever the rulebook (T-1, T-4). `tool.call` (H-17)
// is raised for every tool, these included, by the kernel's pi extension (agents.ts) before execute runs.

import { defineTool } from "@earendil-works/pi-coding-agent";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import type { TSchema } from "typebox";
import { WAIT_DEFAULT_SEC, WAIT_MAX_SEC, WAIT_MIN_SEC } from "../constants.ts";
import { ForumError } from "../forum.ts";
import { MANAGER } from "../constants.ts";
import { PlanError } from "../plan.ts";
import { setMemberState } from "../member_loop.ts";
import type { ForumRuntime } from "../trial.ts";
import { joinThreadTool, listTasks, listThreads, logToolError, openThread, post, readThread } from "./actions.ts";

export const text = (t: string) => ({ content: [{ type: "text" as const, text: t }], details: {} });

/** One forum tool: its pi definition, and the guide line of 04 section 1 (reference_guide.md.j2 `tools`). */
export interface ForumToolSpec {
	readonly name: string;
	readonly label: string;
	readonly description: string;
	readonly parameters: TSchema;
	readonly args: string;
	readonly who: "all" | "manager" | "member";
	run(p: any, callId: string, signal: AbortSignal | undefined): string | Promise<string>;
}

/** Wraps an action as a pi tool: errors other than refusals are logged as notes and rethrown (T-3). */
export function forumTool(rt: ForumRuntime, agent: string, spec: ForumToolSpec): ToolDefinition {
	return defineTool({
		name: spec.name,
		label: spec.label,
		description: spec.description,
		parameters: spec.parameters,
		execute: async (callId: string, p: unknown, signal?: AbortSignal) => {
			try {
				return text(await spec.run(p, callId, signal));
			} catch (e) {
				if (e instanceof ForumError || e instanceof PlanError) logToolError(rt, agent, spec.name, e.message);
				throw e;
			}
		},
	} as any) as unknown as ToolDefinition;
}

const kinds = ["note", "question", "answer", "objection", "approval", "decision"] as const;

/** The specs of the tools every agent has, in fixed kernel order. */
export function sharedToolSpecs(rt: ForumRuntime, agent: string): ForumToolSpec[] {
	return [
		{
			name: "post",
			label: "Post",
			args: "thread, text, kind?",
			who: "all",
			description: "Post a message in a forum thread. Its participants and anyone named as @name receive it as the rules route it. kind tags the post (note, question, answer, objection, approval, decision; default note).",
			parameters: Type.Object({
				thread: Type.String({ description: "Thread id, e.g. T1" }),
				text: Type.String({ description: "The message" }),
				kind: Type.Optional(Type.Union(kinds.map((k) => Type.Literal(k)), { description: "note (default), question, answer, objection, approval or decision" })),
			}),
			run: (p, id) => post(rt, agent, p, id),
		},
		{
			name: "read_thread",
			label: "Read thread",
			args: "thread",
			who: "all",
			description: "Read a forum thread: its header (type, status, owner, participants, tasks, goal) and every post.",
			parameters: Type.Object({ thread: Type.String({ description: "Thread id, e.g. T1" }) }),
			run: (p, id) => readThread(rt, agent, p, id),
		},
		{
			name: "list_threads",
			label: "List threads",
			args: "",
			who: "all",
			description: "List the forum's threads (with how many posts you have not been sent) and every member's state.",
			parameters: Type.Object({}),
			run: () => listThreads(rt, agent),
		},
		{
			name: "list_tasks",
			label: "List tasks",
			args: "",
			who: "all",
			description: "List the plan's tasks (state, owner, collaborators, open dependencies, thread) and the pending requests that involve you.",
			parameters: Type.Object({}),
			run: () => listTasks(rt, agent),
		},
		{
			name: "open_thread",
			label: "Open thread",
			args: "type, title, goal, tasks?",
			who: "all",
			description: "Open a thread of a rulebook thread type, optionally linked to tasks. You own it.",
			parameters: Type.Object({
				type: Type.String({ description: "A thread type of the rulebook, e.g. work" }),
				title: Type.String({ description: "Short title" }),
				goal: Type.String({ description: "What the thread is for and what done means" }),
				tasks: Type.Optional(Type.Array(Type.String(), { description: "Task ids to link, e.g. [\"K2\"]" })),
			}),
			run: (p, id) => openThread(rt, agent, p, id),
		},
		{
			name: "join_thread",
			label: "Join thread",
			args: "thread",
			who: "all",
			description: "Become a participant of a thread, so its posts reach you.",
			parameters: Type.Object({ thread: Type.String({ description: "Thread id" }) }),
			run: (p, id) => joinThreadTool(rt, agent, p, id),
		},
		{
			name: "wait",
			label: "Wait",
			args: "timeout_sec",
			who: "all",
			description: "Block until a forum message arrives for you, or until the timeout. Returns the messages.",
			parameters: Type.Object({ timeout_sec: Type.Optional(Type.Number({ description: `Seconds to wait, ${WAIT_MIN_SEC} to ${WAIT_MAX_SEC} (default ${WAIT_DEFAULT_SEC})` })) }),
			run: async (p, _id, signal) => {
				const t = Math.min(WAIT_MAX_SEC, Math.max(WAIT_MIN_SEC, p.timeout_sec ?? WAIT_DEFAULT_SEC));
				const rec = agent === MANAGER ? undefined : rt.members.get(agent);
				if (rec && rec.state === "working") setMemberState(rt, rec, "waiting");
				try {
					return await rt.ports.wait(rt, agent, t, signal);
				} finally {
					if (rec && rec.state === "waiting" && !rt.stopped) setMemberState(rt, rec, "working");
				}
			},
		},
	];
}

/** The tools every agent has. */
export function sharedTools(rt: ForumRuntime, agent: string): ToolDefinition[] {
	return sharedToolSpecs(rt, agent).map((s) => forumTool(rt, agent, s));
}

export { ForumError };
