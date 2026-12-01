// The trial's trace as the runtime writes it: summary.json and runtime.log lines (forum.jsonl is written by forum.ts;
// the pi session files by pi). 02-architecture.md section 2; moved from runtime.ts unchanged.

import { relative } from "node:path";
import type { Usage } from "./agents.ts";
import { modelId } from "./agents.ts";
import { VERSION } from "./constants.ts";
import type { ForumRuntime, Summary } from "./trial.ts";
import { headSha } from "./workspace.ts";

export function buildSummary(rt: ForumRuntime, x: { startedIso: string; baseSha: string | null; endReason: string; autoCommitted: boolean; commitsUndone: number }): Summary {
	const agents = [...rt.agents.values()];
	const sum = (f: (u: Usage) => number) => agents.reduce((s, a) => s + f(a.usage), 0);
	const refusals = rt.forum.events.flatMap((e) => (e.kind === "refusal" ? [{ agent: e.agent, tool: e.tool, rule: e.rule, reason: e.reason, at: e.at }] : []));
	const endMs = rt.o.now();
	return {
		decorum_version: VERSION,
		mode: rt.o.mode,
		rulebook: rt.rulebook,
		models: {
			authority: modelId(rt.o.authorityModel),
			worker: rt.o.mode === "single" ? null : modelId(rt.o.workerModel),
			authority_thinking: rt.o.authorityThinking,
			worker_thinking: rt.o.mode === "single" ? null : rt.o.workerThinking,
		},
		repo: rt.o.repo,
		started_at: x.startedIso,
		ended_at: new Date(endMs).toISOString(),
		duration_sec: Math.round((endMs - rt.startedAtMs) / 100) / 10,
		end_reason: x.endReason,
		base_sha: x.baseSha,
		final_sha: headSha(rt.o.repo),
		auto_committed: x.autoCommitted,
		commit_policy: rt.o.commitPolicy,
		commits_undone: x.commitsUndone,
		cost_usd: sum((u) => u.costUsd),
		tokens: { input: sum((u) => u.input), output: sum((u) => u.output), cache_read: sum((u) => u.cacheRead), cache_write: sum((u) => u.cacheWrite) },
		llm_calls: sum((u) => u.llmCalls),
		authority_wakes: rt.authorityWakes,
		agents: agents.map((a) => {
			const asg = a.role !== "authority" ? rt.forum.assignmentOf(a.name) : undefined;
			return {
				name: a.name,
				role: a.role,
				model: a.model,
				thinking: a.thinking,
				cwd: a.cwd,
				branch: a.branch ?? null,
				session_file: a.session.sessionFile ? relative(rt.o.outDir, a.session.sessionFile) : null,
				usage: a.usage,
				assignment: asg ? { thread: asg.thread, persona: asg.persona, instructions: asg.instructions, status: asg.status, summary: asg.summary, evidence: asg.evidence } : null,
				errors: a.errors,
			};
		}),
		forum: {
			threads: rt.forum.threads().length,
			posts: rt.forum.events.filter((e) => e.kind === "post").length,
			assignments: rt.forum.assignments().length,
			refusals: refusals.length,
			events: rt.forum.events.length,
		},
		refusals,
		evomas: rt.evomas,
		errors: rt.errors,
	};
}

export function log(rt: ForumRuntime, line: string): void {
	rt.o.log(`[${new Date(rt.o.now()).toISOString()}] ${line}`);
}

export function errorText(e: unknown): string {
	return e instanceof Error ? e.message : String(e);
}
