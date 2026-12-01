// The authority's forum tools (tools/shared.ts has the thread tools every agent gets).

import { defineTool } from "@earendil-works/pi-coding-agent";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { workspaceOption } from "../options.ts";
import type { ForumHost } from "./shared.ts";
import { text, threadTools } from "./shared.ts";

export function authorityTools(host: ForumHost, agent: string): ToolDefinition[] {
	const openThread = defineTool({
		name: "open_thread",
		label: "Open thread",
		description: "Open a forum thread for a piece of work. You own it. Returns its id.",
		parameters: Type.Object({
			title: Type.String({ description: "Short title" }),
			goal: Type.String({ description: "What the thread is for and what done means" }),
		}),
		execute: async (_id, p) => {
			const t = host.forum.openThread(agent, p.title, p.goal);
			return text(`Opened ${t.id} "${t.title}".`);
		},
	});
	const assignWorkers = defineTool({
		name: "assign_workers",
		label: "Assign workers",
		description:
			"Start one or more worker agents on a thread. Each gets a persona and instructions and works until it calls finish. Workers see only their thread and what you write for them.",
		parameters: Type.Object({
			thread: Type.String({ description: "Thread id, e.g. T1" }),
			workers: Type.Array(
				Type.Object({
					name: Type.Optional(Type.String({ description: "Short lowercase name (letters, digits, -); default w1, w2, ..." })),
					persona: Type.String({ description: "Who the worker is and how it works" }),
					instructions: Type.String({ description: "Exactly what to do and what to report back" }),
				}),
				{ minItems: 1 },
			),
		}),
		execute: async (_id, p) => text(await host.assignWorkers(agent, p.thread, p.workers)),
	});
	const closeThread = defineTool({
		name: "close_thread",
		label: "Close thread",
		description: "Close a thread you own, with a summary of the outcome.",
		parameters: Type.Object({
			thread: Type.String({ description: "Thread id" }),
			summary: Type.String({ description: "What was decided or done" }),
		}),
		execute: async (_id, p) => {
			host.forum.closeThread(p.thread, p.summary);
			return text(`Closed ${p.thread}.`);
		},
	});
	const tools: ToolDefinition[] = [openThread, assignWorkers, closeThread, ...threadTools(host, agent)] as unknown as ToolDefinition[];
	if (workspaceOption(host.rulebook) === "isolated") {
		const merge = defineTool({
			name: "merge_worker",
			label: "Merge worker",
			description: "Merge a worker's branch (decorum/<worker>) into your checkout. On a conflict the merge is left in progress for you to resolve with git.",
			parameters: Type.Object({ worker: Type.String({ description: "Worker name" }) }),
			execute: async (_id, p) => text(host.mergeWorker(p.worker)),
		});
		tools.push(merge as unknown as ToolDefinition);
	}
	return tools;
}
