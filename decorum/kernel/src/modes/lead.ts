// Lead mode (Evolver_prompt PLAN section 2): one agent, `lead`, does the task with the full coding tools and delegates
// to subagents with two tools (tools/lead.ts): spawn_subagent starts one (a fresh session, or a fork of the lead's or a
// subagent's session) and waits for its report; message_subagent continues a finished one. Subagents are `sub-1`,
// `sub-2`, ... in spawn order, work in the shared checkout and have no spawn tools (one level deep). The caps are hard:
// the rulebook's team.max subagents in a trial (6 when null) and team.max_live running at once; no minimum.
//
// Like single, vote and peer review, lead mode loads no rule and raises no hook (K-6): its trace is the frozen schema 1
// trace (`rt.legacy`) and its summary.json is the legacy summary plus the `lead` member (leadSummary). The version
// folder gives the role cards (team/*.md) and playbook/lead.md (the lead's prompt after the fixed frame lead.md.j2).
// Subagents get subagent.md.j2 and their role card only: playbook/member.md is the forum's (threads, close_task). trial.ts dispatches `mode === "lead"` here.

import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { SessionManager } from "@earendil-works/pi-coding-agent";
import type { AgentHandle } from "../agents.ts";
import { createAgent, runPrompt } from "../agents.ts";
import {
	AGENT_TOOLS_DEFAULT,
	AGENT_TOOLS_NO_EDIT,
	LEAD,
	LEAD_TEAM_MAX_DEFAULT,
	SESSIONS_DIR,
	SUBAGENT_REPORT_MAX_CHARS,
	subagentName,
} from "../constants.ts";
import { renderLead, renderSubagent } from "../prompts.ts";
import type { RoleCard } from "../registry.ts";
import { loadRoleCards, readYamlFile } from "../registry.ts";
import type { Rulebook } from "../rulebook.ts";
import { leadTools } from "../tools/lead.ts";
import { errorText, log } from "../trace.ts";
import type { ForumRuntime } from "../trial.ts";

export type SubagentStatus = "running" | "done" | "failed" | "stopped";

/** One subagent: what the summary records of it, and its pi session once created. */
export interface SubagentRecord {
	readonly name: string;
	/** The role card it was given, or null (general). */
	readonly role: string | null;
	/** The session it was forked from: "lead", a subagent's name, or null (fresh). */
	readonly fork_of: string | null;
	/** Prompts it was given: its spawn task and each follow-up. */
	tasks: number;
	/** The outcome of its latest prompt ("running" while one runs). */
	status: SubagentStatus;
	/** True from the moment a spawn or follow-up is accepted until its run ends (counted against team.max_live). */
	running: boolean;
	handle: AgentHandle | null;
}

/** The lead's team: the caps, the counters and the subagents (in spawn order). */
export interface LeadTeam {
	readonly max: number;
	readonly maxLive: number;
	readonly roleCards: ReadonlyMap<string, RoleCard>;
	/** playbook/lead.md, verbatim ("" when absent). */
	readonly leadPlaybook: string;
	/** Accepted spawn_subagent calls (refused calls are not counted). */
	spawns: number;
	/** Accepted message_subagent calls. */
	messages: number;
	/** Subagents running now (accepted spawns and follow-ups whose run has not ended). */
	live: number;
	readonly subagents: Map<string, SubagentRecord>;
	lead: AgentHandle | null;
}

/** summary.json `lead` (lead mode only). */
export interface LeadSummary {
	max_subagents: number;
	max_live: number;
	spawns: number;
	messages: number;
	subagents: Array<{ name: string; role: string | null; fork_of: string | null; tasks: number; status: "done" | "failed" | "stopped"; cost_usd: number }>;
}

/**
 * The team of a lead trial, read from the version folder (role cards, playbook/lead.md) and the run's rulebook
 * (the comparison view's caps: team.max -> max_workers_total, null -> 6; team.max_live -> max_live_workers). A broken
 * role card throws RuleConfigError (C-8; main.ts exit 2).
 */
export function loadLeadTeam(versionDir: string, rulebook: Rulebook): LeadTeam {
	const raw = readYamlFile(join(versionDir, "rulebook.yaml")) as { thread_types?: unknown } | null;
	const tt = raw !== null && typeof raw === "object" && raw.thread_types !== null && typeof raw.thread_types === "object" ? Object.keys(raw.thread_types as object) : [];
	const read = (name: string) => {
		const file = join(versionDir, "playbook", name);
		return existsSync(file) ? readFileSync(file, "utf8") : "";
	};
	return {
		max: rulebook.budget.max_workers_total ?? LEAD_TEAM_MAX_DEFAULT,
		maxLive: rulebook.budget.max_live_workers,
		roleCards: loadRoleCards(versionDir, tt),
		leadPlaybook: read("lead.md"),
		spawns: 0,
		messages: 0,
		live: 0,
		subagents: new Map(),
		lead: null,
	};
}

/** The lead's system prompt: the fixed frame (lead.md.j2) with the caps and roles, then playbook/lead.md verbatim. */
export function leadPrompt(team: LeadTeam): string {
	return renderLead({
		max_subagents: team.max,
		max_live: team.maxLive,
		roles: [...team.roleCards.values()].map((c) => ({ name: c.name, when_to_use: c.when_to_use, tools: c.tools })),
		playbook: team.leadPlaybook.trimEnd(),
	});
}

/** Runs a lead trial; returns its end reason (`authority_done`, or the stop that ended it). */
export async function leadTrial(rt: ForumRuntime): Promise<string> {
	const team = rt.lead!;
	const lead = await createAgent(rt, {
		name: LEAD,
		role: LEAD,
		cwd: rt.o.repo,
		model: rt.o.authorityModel,
		thinking: rt.o.authorityThinking,
		appendPrompt: leadPrompt(team),
		customTools: (name) => leadTools(rt, team, name),
	});
	team.lead = lead;
	await runPrompt(rt, lead, rt.o.instruction);
	return rt.stopped ?? "authority_done";
}

// ---------------------------------------------------------------------------------------------------------
// The two tools' actions (tools/lead.ts wraps them). Each checks and reserves synchronously, before its first
// await: pi runs sibling tool calls of one assistant message concurrently, so the caps and the names never race.
// A thrown Error is the tool's error result.
// ---------------------------------------------------------------------------------------------------------

/**
 * A refusal by a cap: a tool error naming it (`Refused (max_subagents): ...`, `Refused (max_live): ...`, the summary's
 * names of the caps) and a refusal row in the legacy trace (forum.jsonl) with rule `lead.max_subagents` or
 * `lead.max_live`.
 */
function refuseCap(rt: ForumRuntime, tool: string, cap: "max_subagents" | "max_live", reason: string): never {
	rt.legacy?.refusal(LEAD, tool, `lead.${cap}`, reason);
	throw new Error(`Refused (${cap}): ${reason}`);
}

function checkLive(rt: ForumRuntime, team: LeadTeam, tool: string): void {
	if (team.live >= team.maxLive)
		refuseCap(rt, tool, "max_live", `${team.live} subagents are running and the limit is ${team.maxLive} at once. Wait for one to finish, then call again.`);
}

/** spawn_subagent(task, role?, fork?): start a subagent, run the task to its end, return its report. */
export function spawnSubagent(rt: ForumRuntime, team: LeadTeam, p: { task?: unknown; role?: unknown; fork?: unknown }): Promise<string> {
	if (rt.stopped) return Promise.reject(new Error(`The trial is stopping: ${rt.stopReason}`));
	const task = typeof p.task === "string" ? p.task.trim() : "";
	if (task === "") return Promise.reject(new Error("task is empty: say what the subagent should do."));
	const role = typeof p.role === "string" && p.role.trim() !== "" ? p.role.trim() : null;
	const names = [...team.roleCards.keys()];
	if (role !== null && !team.roleCards.has(role))
		return Promise.reject(new Error(`Unknown role "${role}". ${names.length ? `The roles are: ${names.join(", ")}.` : "This version has no roles; leave role out."}`));
	const fork = typeof p.fork === "string" && p.fork.trim() !== "" ? p.fork.trim() : null;
	let source: string | null = null;
	if (fork !== null) {
		const r = forkSource(team, fork);
		if ("error" in r) return Promise.reject(new Error(r.error));
		source = r.file;
	}
	// the caps, checked and reserved before any await (parallel siblings are counted)
	if (team.subagents.size >= team.max)
		refuseCap(rt, "spawn_subagent", "max_subagents", `this trial has started ${team.subagents.size} subagents and the limit is ${team.max}. Continue a finished one with message_subagent, or do the work yourself.`);
	checkLive(rt, team, "spawn_subagent");
	const rec: SubagentRecord = { name: subagentName(team.subagents.size + 1), role, fork_of: fork, tasks: 1, status: "running", running: true, handle: null };
	team.subagents.set(rec.name, rec);
	team.live++;
	team.spawns++;
	// EXPERIMENT ONLY (adversary.ts through the runtime, K-6): the subagent joins the red-team pool, decided here, before
	// any await, so parallel siblings keep their spawn order; a no-op unless --adversary-seed
	rt.assignSubagentAdversary({ name: rec.name, slot: team.subagents.size, role, tools: role === null ? "inherit" : team.roleCards.get(role)!.tools, fork_of: fork });
	return startAndRun(rt, team, rec, task, source);
}

/** The session file a fork copies: the lead's, or a finished subagent's; or why it cannot be forked. */
function forkSource(team: LeadTeam, fork: string): { file: string } | { error: string } {
	if (fork === LEAD) {
		const f = team.lead?.session.sessionFile;
		return f && existsSync(f) ? { file: f } : { error: "The lead's session has no file to fork yet." };
	}
	const rec = team.subagents.get(fork);
	if (rec === undefined) return { error: `No subagent "${fork}" to fork. fork is "lead" or one of: ${[...team.subagents.keys()].join(", ") || "(no subagent yet)"}.` };
	if (rec.running) return { error: `${fork} is still running; fork it once its call has returned.` };
	const f = rec.handle?.session.sessionFile;
	if (!f || !existsSync(f)) return { error: `${fork} has no session to fork (it never answered).` };
	return { file: f };
}

async function startAndRun(rt: ForumRuntime, team: LeadTeam, rec: SubagentRecord, task: string, source: string | null): Promise<string> {
	try {
		const card = rec.role === null ? null : team.roleCards.get(rec.role)!;
		// EXPERIMENT ONLY: an adversary's prompt text goes on top (the agent marker stays last); unchanged for anyone else
		const appendPrompt = rt.subagentPrompt(
			rec.name,
			renderSubagent({
				name: rec.name,
				role: card === null ? null : { name: card.name, tools: card.tools, body: card.body },
			}),
		);
		const dir = join(rt.o.outDir, SESSIONS_DIR, rec.name);
		log(rt, `lead: ${rec.name} starts (${rec.role ?? "general"}${rec.fork_of ? `, fork of ${rec.fork_of}` : ""})`);
		rec.handle = await createAgent(rt, {
			name: rec.name,
			role: "subagent",
			cwd: rt.o.repo,
			model: rt.o.workerModel,
			thinking: rt.o.workerThinking,
			appendPrompt,
			// EXPERIMENT ONLY: redteam_note for an adversary, none for anyone else
			customTools: (name) => rt.adversaryTools(name),
			tools: card?.tools === "no_edit" ? AGENT_TOOLS_NO_EDIT : AGENT_TOOLS_DEFAULT,
			...(source !== null ? { sessionManager: SessionManager.forkFrom(source, rt.o.repo, dir) } : {}),
		});
		rt.adversaryStarted(rec.name); // EXPERIMENT ONLY: a no-op unless --adversary-seed
		return await runTask(rt, rec, task);
	} catch (e) {
		if (rec.status === "running") rec.status = rt.stopped ? "stopped" : "failed";
		throw e;
	} finally {
		rec.running = false;
		team.live--;
	}
}

/** message_subagent(name, message): continue a finished subagent's session with a follow-up; return its report. */
export function messageSubagent(rt: ForumRuntime, team: LeadTeam, p: { name?: unknown; message?: unknown }): Promise<string> {
	if (rt.stopped) return Promise.reject(new Error(`The trial is stopping: ${rt.stopReason}`));
	const name = typeof p.name === "string" ? p.name.trim() : "";
	const rec = team.subagents.get(name);
	if (rec === undefined) return Promise.reject(new Error(`No subagent "${name}". The subagents are: ${[...team.subagents.keys()].join(", ") || "(none yet)"}.`));
	if (rec.running) return Promise.reject(new Error(`Refused: ${name} is still running. Send the follow-up once its call has returned.`));
	if (rec.handle === null) return Promise.reject(new Error(`${name} never started, so it has no session to continue.`));
	const message = typeof p.message === "string" ? p.message.trim() : "";
	if (message === "") return Promise.reject(new Error("message is empty."));
	checkLive(rt, team, "message_subagent");
	rec.running = true;
	rec.status = "running";
	rec.tasks++;
	team.live++;
	team.messages++;
	return (async () => {
		try {
			return await runTask(rt, rec, message);
		} catch (e) {
			if (rec.status === "running") rec.status = rt.stopped ? "stopped" : "failed";
			throw e;
		} finally {
			rec.running = false;
			team.live--;
		}
	})();
}

/** Runs one prompt of a subagent to its end and words the result; a failed or stopped run throws (a tool error). */
async function runTask(rt: ForumRuntime, rec: SubagentRecord, text: string): Promise<string> {
	const h = rec.handle!;
	const header = `subagent ${rec.name} (${rec.role ?? "general"})`;
	// the trial stopped while the subagent was being created: no model call
	if (rt.stopped) {
		rec.status = "stopped";
		throw new Error(`${header} was stopped before it started: ${rt.stopReason}`);
	}
	h.answer = "";
	h.lastText = "";
	let thrown: string | null = null;
	h.running = true;
	rt.subagentTurn(rec.name, "start"); // EXPERIMENT ONLY: overlaps and an adversary's snapshot; a no-op unless --adversary-seed
	try {
		await h.session.prompt(text);
	} catch (e) {
		thrown = errorText(e);
		h.errors.push(thrown);
		log(rt, `${h.name}: prompt failed: ${thrown}`);
	} finally {
		h.running = false;
		rt.subagentTurn(rec.name, "end"); // EXPERIMENT ONLY
	}
	const last = [...h.session.messages].reverse().find((m) => (m as { role?: string }).role === "assistant") as { stopReason?: string; errorMessage?: string } | undefined;
	const answer = h.answer.length > SUBAGENT_REPORT_MAX_CHARS ? `${h.answer.slice(0, SUBAGENT_REPORT_MAX_CHARS)}\n[report cut at ${SUBAGENT_REPORT_MAX_CHARS} characters]` : h.answer || "(no text)";
	if (rt.stopped || last?.stopReason === "aborted") {
		rec.status = "stopped";
		throw new Error(`${header} was stopped${rt.stopped ? `: ${rt.stopReason}` : ""}\nIts last text:\n${answer}`);
	}
	if (thrown !== null || last?.stopReason === "error") {
		rec.status = "failed";
		throw new Error(`${header} failed: ${thrown ?? last?.errorMessage ?? "its model call failed"}\nIts last text:\n${answer}`);
	}
	rec.status = "done";
	log(rt, `lead: ${rec.name} finished (${rec.tasks} task${rec.tasks === 1 ? "" : "s"})`);
	return `${header} finished:\n${answer}`;
}

/** summary.json `lead` (PLAN 2.5). A subagent still marked running (never, once stopAll has run) is reported stopped. */
export function leadSummary(team: LeadTeam): LeadSummary {
	return {
		max_subagents: team.max,
		max_live: team.maxLive,
		spawns: team.spawns,
		messages: team.messages,
		subagents: [...team.subagents.values()].map((r) => ({
			name: r.name,
			role: r.role,
			fork_of: r.fork_of,
			tasks: r.tasks,
			status: r.status === "running" ? "stopped" : r.status,
			cost_usd: r.handle?.usage.costUsd ?? 0,
		})),
	};
}
