// The authority's forum tools (tools/shared.ts has the thread tools every agent gets).

import { join } from "node:path";
import { defineTool } from "@earendil-works/pi-coding-agent";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { createAgent } from "../agents.ts";
import { WORKER_NAME_RE, WORKTREES_DIR } from "../constants.ts";
import { ForumError } from "../forum.ts";
import { actorOf } from "../hooks.ts";
import { workerLoop } from "../member_loop.ts";
import { workspaceOption } from "../options.ts";
import { AUTHORITY, workerFirstPrompt, workerSystemPrompt } from "../prompts.ts";
import { log } from "../trace.ts";
import type { ForumRuntime } from "../trial.ts";
import { commitAll, createIsolatedWorkspace, mergeBranch } from "../workspace.ts";
import { workerTools } from "./member.ts";
import type { ForumHost, WorkerSpec } from "./shared.ts";
import { text, threadTools, throwIfRefused } from "./shared.ts";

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

// ---------- what the runtime does for these tools (ForumHost; moved from runtime.ts unchanged) ----------

export function assignWorkers(rt: ForumRuntime, by: string, threadId: string, specs: WorkerSpec[]): Promise<string> {
	const run = rt.assignLock.then(() => assignWorkersNow(rt, by, threadId, specs));
	rt.assignLock = run.catch(() => undefined);
	return run;
}

export async function assignWorkersNow(rt: ForumRuntime, by: string, threadId: string, specs: WorkerSpec[]): Promise<string> {
	if (rt.stopped) throw new ForumError(`The trial is stopping: ${rt.stopReason}`);
	const thread = rt.forum.thread(threadId);
	if (thread.status === "closed") throw new ForumError(`Thread ${threadId} is closed.`);
	if (!specs.length) throw new ForumError("Give at least one worker.");
	// member.spawn once per batch, before the names are resolved (H-8): `members` carry provisional names.
	const members = specs.map((spec, i) => ({ name: spec.name?.trim().toLowerCase() || `w${rt.totalWorkers + i + 1}`, role_card: null, persona: spec.persona }));
	throwIfRefused(rt.raise("member.spawn", { actor: actorOf(by), thread: null, task: null, members, count: specs.length, cause: "assign_workers" }, { agent: by, tool: "assign_workers" }));
	const names: string[] = [];
	for (const spec of specs) {
		let name = spec.name?.trim().toLowerCase();
		if (!name) {
			let i = rt.totalWorkers + names.length + 1;
			while (rt.agents.has(`w${i}`) || names.includes(`w${i}`)) i++;
			name = `w${i}`;
		}
		if (!WORKER_NAME_RE.test(name) || name === AUTHORITY) throw new ForumError(`"${name}" is not a valid worker name: lowercase letters, digits and -, starting with a letter.`);
		if (rt.agents.has(name) || names.includes(name)) throw new ForumError(`A worker named "${name}" already exists; post in its thread to give it more work, or pick another name.`);
		names.push(name);
	}
	const started: string[] = [];
	for (let i = 0; i < specs.length; i++) {
		const name = names[i]!;
		const spec = specs[i]!;
		let cwd = rt.o.repo;
		let branch: string | undefined;
		if (workspaceOption(rt.rulebook) === "isolated") {
			const ws = createIsolatedWorkspace(rt.o.repo, join(rt.o.workDir, WORKTREES_DIR), name);
			cwd = ws.dir;
			branch = ws.branch;
		}
		const assignment = rt.forum.assign(threadId, name, spec.persona, spec.instructions);
		rt.totalWorkers++;
		const w = await createAgent(rt, {
			name,
			role: "worker",
			cwd,
			branch,
			model: rt.o.workerModel,
			thinking: rt.o.workerThinking,
			appendPrompt: workerSystemPrompt(rt.rulebook, { name, cwd, branch, thread: rt.forum.thread(threadId), assignment, commitPolicy: rt.o.commitPolicy }),
			customTools: (h) => workerTools(rt, h),
		});
		w.loop = workerLoop(rt, w, workerFirstPrompt(assignment));
		started.push(`${name}${branch ? ` (worktree ${cwd}, branch ${branch})` : ""}`);
		log(rt, `${by} assigned ${name} to ${threadId}`);
	}
	return `Started ${started.join(", ")} on ${threadId}. Their messages will reach you as they post or finish.`;
}

export function mergeWorker(rt: ForumRuntime, worker: string): string {
	const w = rt.agents.get(worker);
	if (!w || w.role !== "worker" || !w.branch) throw new ForumError(`No worker "${worker}" with a branch.`);
	if (!w.finished) commitAll(w.cwd, `${worker}: work in progress, committed for a merge`);
	const r = mergeBranch(rt.o.repo, w.branch);
	return r.ok ? `Merged ${w.branch}.\n${r.output}` : `The merge of ${w.branch} stopped:\n${r.output}\nResolve it with git in ${rt.o.repo}, or run git merge --abort.`;
}
