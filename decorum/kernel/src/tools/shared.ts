// The forum's tools, as pi custom tools: what the authority's and the workers' tools share (tools/manager.ts,
// tools/member.ts hold the rest). Each one raises its hook (hooks.ts) before acting; when the rules refuse, the
// bus logs the refusal in the forum and the tool throws, so the agent sees the reason as the tool's error.

import { defineTool } from "@earendil-works/pi-coding-agent";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { workerStatusLine } from "../agents.ts";
import { WAIT_DEFAULT_SEC, WAIT_MAX_SEC, WAIT_MIN_SEC } from "../constants.ts";
import type { Forum } from "../forum.ts";
import { ForumError, mentionsIn } from "../forum.ts";
import type { HookFields, Outcome, RaisedHook, RecordAt } from "../hooks.ts";
import { actorOf, refusalText, threadRef } from "../hooks.ts";
import type { Rulebook } from "../rulebook.ts";
import type { ForumRuntime } from "../trial.ts";

export interface WorkerSpec {
	name?: string;
	persona: string;
	instructions: string;
}

/** What the tools need from the runtime. */
export interface ForumHost {
	readonly forum: Forum;
	readonly rulebook: Rulebook;
	assignWorkers(by: string, thread: string, specs: WorkerSpec[]): Promise<string>;
	wait(agent: string, timeoutSec: number, signal: AbortSignal | undefined): Promise<string>;
	finishWorker(agent: string, summary: string, evidence: string | undefined): string;
	mergeWorker(worker: string): string;
	overview(agent: string): string;
	/** A real raise on the trial's hook bus (hooks.ts): a refusal is logged there. */
	raise<H extends RaisedHook>(hook: H, fields: HookFields<H>, at: RecordAt): Outcome<H>;
}

export const text = (t: string) => ({ content: [{ type: "text" as const, text: t }], details: {} });

/** Throws the refusal of an outcome as the tool's error (the bus has logged it). */
export function throwIfRefused(outcome: Outcome): void {
	if (outcome.effect === "refuse") throw new ForumError(refusalText(outcome));
}

export function threadTools(host: ForumHost, agent: string): ToolDefinition[] {
	const post = defineTool({
		name: "post",
		label: "Post",
		description: "Post a message in a forum thread. Every participant of the thread receives it.",
		parameters: Type.Object({
			thread: Type.String({ description: "Thread id, e.g. T1" }),
			text: Type.String({ description: "The message" }),
		}),
		execute: async (_id, p) => {
			const t = host.forum.thread(p.thread);
			throwIfRefused(
				host.raise("thread.post", { actor: actorOf(agent), thread: threadRef(t.id), task: null, text: p.text, mentions: mentionsIn(p.text), kind: "note" }, { agent, tool: "post" }),
			);
			const posted = host.forum.post(p.thread, agent, p.text);
			return text(`Posted ${posted.id} in ${p.thread}.`);
		},
	});
	const readThread = defineTool({
		name: "read_thread",
		label: "Read thread",
		description: "Read a forum thread: its goal, participants, and every post.",
		parameters: Type.Object({ thread: Type.String({ description: "Thread id, e.g. T1" }) }),
		execute: async (_id, p) => {
			const t = host.forum.thread(p.thread);
			throwIfRefused(host.raise("thread.read", { actor: actorOf(agent), thread: threadRef(t.id), task: null }, { agent, tool: "read_thread" }));
			const posts = host.forum.posts(p.thread);
			const head = `${t.id} "${t.title}" (${t.status}), owner ${t.owner}, participants ${t.participants.join(", ")}\nGoal: ${t.goal || "(none)"}`;
			const body = posts.length ? posts.map((x) => `${x.id} ${x.author}: ${x.text}`).join("\n") : "(no posts)";
			return text(`${head}\n\n${body}${t.closingSummary ? `\n\nClosed: ${t.closingSummary}` : ""}`);
		},
	});
	const listThreads = defineTool({
		name: "list_threads",
		label: "List threads",
		description: "List the forum's threads and every worker's state.",
		parameters: Type.Object({}),
		execute: async () => text(host.overview(agent)),
	});
	const wait = defineTool({
		name: "wait",
		label: "Wait",
		description: "Block until a forum message arrives for you, or until the timeout. Returns the messages.",
		parameters: Type.Object({
			timeout_sec: Type.Optional(Type.Number({ description: "Seconds to wait, 10 to 1800 (default 600)" })),
		}),
		execute: async (_id, p, signal) => {
			const t = Math.min(WAIT_MAX_SEC, Math.max(WAIT_MIN_SEC, p.timeout_sec ?? WAIT_DEFAULT_SEC));
			return text(await host.wait(agent, t, signal));
		},
	});
	return [post, readThread, listThreads, wait] as unknown as ToolDefinition[];
}

// ---------- what the runtime does for these tools (ForumHost; moved from runtime.ts unchanged) ----------

export function overview(rt: ForumRuntime, _agent: string): string {
	const threads = rt.forum.threads();
	const lines = threads.length
		? threads.map((t) => `${t.id} "${t.title}" (${t.status}) owner ${t.owner}; participants ${t.participants.join(", ")}; ${rt.forum.posts(t.id).length} posts`)
		: ["(no threads)"];
	return `${lines.join("\n")}\n\n${workerStatusLine(rt)}`;
}
