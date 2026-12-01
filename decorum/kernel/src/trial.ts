// The decorum runtime: one process that hosts the authority agent and its workers as pi sessions, owns the
// forum, delivers forum messages between agents, enforces the rulebook at every tool call, and at the end
// commits what is left and writes the trial's trace (forum.jsonl, one pi session file per agent, summary.json).
// The same runtime runs the conditions the forum is compared with: one agent alone (single), and two of EvoMAS's
// systems (vote: N workers, then an aggregator; peer-review: N creators, N reviewers, N revisers, then an aggregator;
// modes/evomas.ts).
//
// trial.ts is the trial driver: the runtime's options and state, start-up, mode dispatch, end-of-trial git handling.
// The rest of what runtime.ts held is split by responsibility (02-architecture.md section 2): agents.ts,
// manager_loop.ts, member_loop.ts, delivery.ts, limits.ts, trace.ts, tools/*, modes/evomas.ts.

import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Model } from "@earendil-works/pi-ai";
import type { ModelRuntime } from "@earendil-works/pi-coding-agent";
import type { AgentHandle, Usage } from "./agents.ts";
import { createAgent, modelId } from "./agents.ts";
import { FORUM_LOG_FILE, MANAGER_WAKES_MAX, SUMMARY_FILE, VERSION, WORK_DIR_DEFAULT, WORKER_NUDGES_MAX } from "./constants.ts";
import { route, wait } from "./delivery.ts";
import { Forum } from "./forum.ts";
import type { LegacySummary } from "./modes/legacy_trace.ts";
import { LegacyForum } from "./modes/legacy_trace.ts";
import type { RaisedHook, HookFields, Outcome, RecordAt } from "./hooks.ts";
import { forumHookHost, HookBus, loadRules } from "./hooks.ts";
import { startWallTimer, stop, stopAll } from "./limits.ts";
import type { MemberRecord } from "./member_loop.ts";
import { authorityLoop } from "./manager_loop.ts";
import type { AgentReport, ApplyResult, LayerSpec, Topology } from "./modes/evomas.ts";
import { DEFAULT_AGENTS, DEFAULT_RESERVE, layeredTrial } from "./modes/evomas.ts";
import { AUTHORITY, authoritySystemPrompt } from "./prompts.ts";
import type { RulebookView, ToolCallRecord } from "./api.ts";
import type { Rulebook } from "./rulebook.ts";
import { legacyRulebookView } from "./rulebook.ts";
import type { Scheduler, TimerHandle } from "./scheduler.ts";
import { realScheduler } from "./scheduler.ts";
import { assignWorkers, authorityTools, mergeWorker } from "./tools/manager.ts";
import { finishWorker } from "./tools/member.ts";
import type { ForumHost, WorkerSpec } from "./tools/shared.ts";
import { overview } from "./tools/shared.ts";
import type { TrialStats } from "./trace.ts";
import { buildLegacySummary, buildSummary, emptyStats, errorText, log, TraceLog } from "./trace.ts";
import { PlanStore } from "./plan.ts";
import type { ForumVersion, RuleModes } from "./registry.ts";
import { ENFORCE_ALL } from "./registry.ts";
import { Requests } from "./requests.ts";
import { commitAll, headSha, prepareGit, removeStaleIndexLock, resetToBase } from "./workspace.ts";

export type Mode = "forum" | "single" | Topology;

/** The modes that run one of EvoMAS's systems (modes/evomas.ts). */
export const isEvomas = (m: Mode): m is Topology => m === "vote" || m === "peer-review";
export type CommitPolicy = "commit" | "leave";
export type ThinkingLevel = "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";

export interface RuntimeOptions {
	instruction: string;
	repo: string;
	outDir: string;
	mode: Mode;
	rulebook: Rulebook;
	/**
	 * Forum mode: the version folder whose rules/ the trial loads at start (main.ts `--version-dir`, B-1). Required in
	 * forum mode; the other modes load no rules (K-6) and ignore it. main.ts has already checked the folder
	 * (manifest.ts loadVersion) and read its rulebook.yaml into `rulebook`.
	 */
	versionDir?: string;
	modelRuntime: ModelRuntime;
	authorityModel: Model<any>;
	workerModel: Model<any>;
	authorityThinking: ThinkingLevel;
	workerThinking: ThinkingLevel;
	/** Where isolated worktrees and pi's private agent dir go. Default: <outDir>/../decorum-work under /tmp. */
	workDir?: string;
	/** How many times the authority may be woken after ending its turn. */
	maxAuthorityWakes?: number;
	/** How many times a worker that stops without finish() is nudged before it is marked stopped. */
	maxWorkerNudges?: number;
	/**
	 * What the benchmark grades. "commit" (DeepSWE: the committed diff from the base): the authority commits and the
	 * runtime commits anything left at the end. "leave" (SWE-bench Pro: the working tree): nobody commits, and if an
	 * agent committed anyway the runtime moves HEAD back to the base, keeping every change in the working tree.
	 */
	commitPolicy?: CommitPolicy;
	/** A wall-clock cap from the benchmark (its agent time limit less a margin for wrapping up); the tighter of this and the rulebook's applies. */
	wallClockSec?: number;
	/** Vote and peer review: the agents in each layer (default 5 for a vote, 6 for peer review). At most max_live_workers coding agents work at once. */
	agentsPerLayer?: number;
	/** Vote and peer review: the task's id, which the readers' prompt names ("Instance ID: ..."). */
	instanceId?: string;
	/**
	 * Vote and peer review: the share of the trial's dollars and wall clock kept for the read-only layers after the
	 * coding agents (default 0.15 for a vote, 0.45 for peer review). Each layer is stopped when its share is spent, so a
	 * trial never ends with patches and no aggregator to read them.
	 */
	aggregatorReserve?: number;
	/** The clock and the timers (the wall clock, `wait` timeouts, the aggregator's warning, layer ends). Default: the real ones. */
	scheduler?: Scheduler;
	/**
	 * The clock alone, kept from before the scheduler; it overrides the scheduler's now(). Do not combine it with
	 * `scheduler`: timer delays would be computed on this clock and run on the scheduler's.
	 */
	now?: () => number;
	log?: (line: string) => void;
}

export interface Summary {
	decorum_version: string;
	mode: Mode;
	rulebook: Rulebook;
	models: { authority: string; worker: string | null; authority_thinking: ThinkingLevel; worker_thinking: ThinkingLevel | null };
	repo: string;
	started_at: string;
	ended_at: string;
	duration_sec: number;
	end_reason: string;
	base_sha: string | null;
	final_sha: string | null;
	auto_committed: boolean;
	commit_policy: CommitPolicy;
	/** Under "leave": commits agents made that the runtime undid (their changes stay in the working tree). */
	commits_undone: number;
	cost_usd: number;
	tokens: { input: number; output: number; cache_read: number; cache_write: number };
	llm_calls: number;
	authority_wakes: number;
	agents: Array<{
		name: string;
		role: string;
		model: string;
		thinking: ThinkingLevel;
		cwd: string;
		branch: string | null;
		session_file: string | null;
		usage: Usage;
		assignment: { thread: string; persona: string; instructions: string; status: string; summary?: string; evidence?: string } | null;
		errors: string[];
	}>;
	forum: { threads: number; posts: number; assignments: number; refusals: number; events: number };
	refusals: Array<{ agent: string; tool: string; rule: string; reason: string; at: string }>;
	/** Vote and peer review: what each agent handed on, layer by layer, and what became of the aggregator's answer. */
	evomas: EvomasSummary | null;
	errors: string[];
}

export interface EvomasSummary {
	topology: Topology;
	agents_per_layer: number;
	/** The share of the dollars and the clock kept for the read-only layers. */
	reserve: number;
	layers: Array<{ role: string; kind: LayerSpec["kind"]; reports: AgentReport[]; stopped: string | null }>;
	aggregator: {
		ran: boolean;
		/** The aggregator's whole answer, before cleaning, in characters. */
		answer_chars: number;
		error: string | null;
		/** The cleaned patch, in bytes; 0 when the answer held no diff. */
		patch_bytes: number;
		patch_files: string[];
		apply: ApplyResult | null;
		/** The earlier agent whose report, cleaned, is the final patch, or null when the aggregator wrote its own. */
		same_as: string | null;
		/** When the first patch did not apply: that patch, and the length of the corrected answer asked for once (the fields above then describe the corrected one). */
		retry?: { first: { answer_chars: number; patch_bytes: number; patch_files: string[]; apply: ApplyResult | null }; answer_chars: number } | null;
	};
}

export class ForumRuntime implements ForumHost {
	// The trial's state. trial.ts owns it; the modules of the split (agents, manager_loop, member_loop, delivery, limits,
	// trace, tools/*, modes/evomas) read and change it through the runtime they are handed.
	/**
	 * Forum mode's forum (writes forum.jsonl in forum mode). In the comparison modes it is an unused in-memory forum
	 * with no log: they write their trace through `legacy` (W4.19).
	 */
	readonly forum: Forum;
	/** Single, vote and peer review: the frozen pre-v2 trace (modes/legacy_trace.ts) they write forum.jsonl with. Null in forum mode. */
	readonly legacy: LegacyForum | null;
	readonly rulebook: Rulebook;
	/** The rulebook as the rules read it (S-10): the legacy rulebook with the effective wall clock. */
	readonly rulebookView: RulebookView;
	/** Forum mode: the rules of the version folder, loaded at trial start (hooks.ts). Null in the other modes (K-6). */
	readonly hooks: HookBus | null;
	/** Forum mode: the version folder the rules were loaded from (logged to runtime.log at trial start). */
	readonly versionDir: string | null;
	/** Forum mode: each agent's tool calls the `tool.call` hook allowed, oldest first (S-10b). */
	readonly toolCalls = new Map<string, ToolCallRecord[]>();
	/** Tool calls recorded and still running, by pi's tool call id. */
	readonly pendingToolCalls = new Map<string, ToolCallRecord>();
	readonly o: Required<Omit<RuntimeOptions, "workDir" | "log" | "now" | "scheduler" | "versionDir">> & { workDir: string; now: () => number; log: (line: string) => void };
	/** Every timer the runtime sets goes through this. */
	readonly scheduler: Scheduler;
	readonly agents = new Map<string, AgentHandle>();
	readonly startedAtMs: number;
	stopped: string | null = null;
	stopReason = "";
	readonly abort = new AbortController();
	authorityWake: (() => void) | null = null;
	authorityWakes = 0;
	totalWorkers = 0;
	/** assign_workers calls run one at a time: pi runs a message's tool calls in parallel, and the cap and the names must not race. */
	assignLock: Promise<unknown> = Promise.resolve();
	readonly errors: string[] = [];
	wallTimer: TimerHandle | null = null;
	/** Vote and peer review: the layer running now, the share of the budget it may spend, and why it was stopped. */
	layer: { index: number; end: number; stopped: string | null } | null = null;
	evomas: EvomasSummary | null = null;

	// ---- forum v2 (M4 S0): inert until the streams switch forum mode over; unused in the comparison modes ----
	/** The plan: tasks, team, planned threads (plan.ts; stream C). */
	readonly plan = new PlanStore();
	/** Requests opened by `defer` (requests.ts; stream B). */
	readonly requests = new Requests();
	/** Members by name, in creation order (member_loop.ts; stream C). The manager is not a member. */
	readonly members = new Map<string, MemberRecord>();
	/** The schema 2 trace (trace.ts; stream D). Inert: writes nothing until forum mode emits through it. */
	readonly trace = new TraceLog();
	/** The loaded forum version (registry.ts loadForumVersion; stream A), or null until loaded / outside forum mode. */
	registry: ForumVersion | null = null;
	/** --rule-mode, resolved (stream A parses, stream B applies). */
	ruleModes: RuleModes = ENFORCE_ALL;
	/** Counters for summary.json (trace.ts TrialStats). */
	readonly stats: TrialStats = emptyStats();

	constructor(opts: RuntimeOptions) {
		const scheduler = opts.scheduler ?? realScheduler;
		const now = opts.now ?? (() => scheduler.now());
		this.o = {
			maxAuthorityWakes: MANAGER_WAKES_MAX,
			maxWorkerNudges: WORKER_NUDGES_MAX,
			commitPolicy: "commit",
			wallClockSec: undefined as unknown as number,
			instanceId: "",
			...opts,
			agentsPerLayer: opts.agentsPerLayer ?? (isEvomas(opts.mode) ? DEFAULT_AGENTS[opts.mode] : 0),
			aggregatorReserve: opts.aggregatorReserve ?? (isEvomas(opts.mode) ? DEFAULT_RESERVE[opts.mode] : 0),
			workDir: opts.workDir ?? WORK_DIR_DEFAULT,
			now,
			log: opts.log ?? ((line) => process.stdout.write(line + "\n")),
		};
		// The tighter of the rulebook's clock and the benchmark's is the one enforced, and the one agents are told.
		const ruleWall = opts.rulebook.budget.wall_clock_sec;
		const wall = opts.wallClockSec !== undefined ? (ruleWall === null ? opts.wallClockSec : Math.min(ruleWall, opts.wallClockSec)) : ruleWall;
		this.rulebook = { ...opts.rulebook, budget: { ...opts.rulebook.budget, wall_clock_sec: wall } };
		this.rulebookView = legacyRulebookView(this.rulebook);
		// Trial start: the rules load before anything is written; a broken rule file is a configuration error (exit 2, R-16).
		if (opts.mode === "forum" && !opts.versionDir) throw new Error("ForumRuntime: forum mode needs the version folder (versionDir; main.ts --version-dir).");
		this.versionDir = opts.mode === "forum" ? opts.versionDir! : null;
		this.hooks = this.versionDir !== null ? new HookBus(loadRules(this.versionDir), forumHookHost(this)) : null;
		this.scheduler = scheduler;
		this.startedAtMs = now();
		mkdirSync(opts.outDir, { recursive: true });
		const logPath = join(opts.outDir, FORUM_LOG_FILE);
		const clock = () => new Date(now());
		if (opts.mode === "forum") {
			this.forum = new Forum({ logPath, now: clock });
			this.forum.subscribe((ev) => route(this, ev));
			this.legacy = null;
		} else {
			// The comparison modes deliver nothing between agents (route() was a no-op for them): no subscription.
			this.forum = new Forum({ now: clock });
			this.legacy = new LegacyForum({ logPath, now: clock });
		}
	}

	// ---------- the trial ----------

	async run(): Promise<Summary | LegacySummary> {
		const startedIso = new Date(this.startedAtMs).toISOString();
		prepareGit(this.o.repo);
		const baseSha = headSha(this.o.repo);
		startWallTimer(this);
		const evomas = isEvomas(this.o.mode);
		log(this,
			`decorum ${VERSION}: mode=${this.o.mode} rulebook=${this.rulebook.name} ${evomas ? "aggregator" : "authority"}=${modelId(this.o.authorityModel)} worker=${this.o.mode === "single" ? "-" : modelId(this.o.workerModel)}${evomas ? ` agents_per_layer=${this.o.agentsPerLayer} reserve=${this.o.aggregatorReserve}` : ""} repo=${this.o.repo}`,
		);
		// runtime.log only: forum.jsonl and summary.json (which the goldens compare) do not name the folder.
		if (this.hooks !== null) log(this, `version: ${this.versionDir} (${this.hooks.rules.length} rules: ${this.hooks.rules.map((r) => r.info.key).join(", ")})`);
		let endReason = "authority_done";
		try {
			if (evomas) {
				if (!baseSha) throw new Error(`${this.o.repo} has no commit to diff the coding agents' work against.`);
				endReason = await layeredTrial(this, baseSha);
			} else {
				const authority = await createAgent(this, {
					name: AUTHORITY,
					role: "authority",
					cwd: this.o.repo,
					model: this.o.authorityModel,
					thinking: this.o.authorityThinking,
					appendPrompt:
						this.o.mode === "forum"
							? authoritySystemPrompt(this.rulebook, { repo: this.o.repo, workerModel: modelId(this.o.workerModel), commitPolicy: this.o.commitPolicy })
							: "",
					customTools: (h) => (this.o.mode === "forum" ? authorityTools(this, h) : []),
				});
				endReason = await authorityLoop(this, authority);
			}
		} catch (e) {
			endReason = "error";
			this.errors.push(errorText(e));
			log(this, `error: ${errorText(e)}`);
		}
		if (this.stopped) endReason = this.stopped;
		await stopAll(this, this.stopped ? this.stopReason : evomas ? `The ${this.o.mode === "vote" ? "vote" : "peer review"} is over.` : "The authority ended the trial.");
		if (this.wallTimer) this.scheduler.clearTimeout(this.wallTimer);
		let autoCommitted = false;
		let commitsUndone = 0;
		// An agent's git command killed by a stop can leave index.lock behind; no agent is running now.
		if (removeStaleIndexLock(this.o.repo)) log(this, "removed a stale .git/index.lock left by a stopped command");
		if (this.o.commitPolicy === "commit") {
			const c = commitAll(this.o.repo, "decorum: commit work left uncommitted at the end of the trial");
			autoCommitted = c.committed;
			if (!c.ok) this.errors.push(`final commit failed: ${c.output}`);
			if (c.committed) log(this, "committed the work left uncommitted at the end of the trial");
		} else if (baseSha) {
			const r = resetToBase(this.o.repo, baseSha);
			commitsUndone = r.commitsUndone;
			if (!r.ok) this.errors.push(`could not move HEAD back to the base: ${r.output}`);
			if (r.commitsUndone) log(this, `agents made ${r.commitsUndone} commit(s); HEAD moved back to the base, every change kept in the working tree`);
		}
		const x = { startedIso, baseSha, endReason, autoCommitted, commitsUndone };
		const summary = this.legacy !== null ? buildLegacySummary(this, x) : buildSummary(this, x);
		writeFileSync(join(this.o.outDir, SUMMARY_FILE), JSON.stringify(summary, null, 2) + "\n");
		for (const a of this.agents.values()) a.session.dispose();
		log(this, `done: end_reason=${endReason} cost=$${summary.cost_usd.toFixed(4)} agents=${summary.agents.length} threads=${summary.forum.threads} posts=${summary.forum.posts}`);
		return summary;
	}

	// ---------- ForumHost: what the tools call (tools/*, delivery.ts) ----------

	assignWorkers(by: string, threadId: string, specs: WorkerSpec[]): Promise<string> {
		return assignWorkers(this, by, threadId, specs);
	}

	wait(agent: string, timeoutSec: number, signal: AbortSignal | undefined): Promise<string> {
		return wait(this, agent, timeoutSec, signal);
	}

	finishWorker(agent: string, summary: string, evidence: string | undefined): string {
		return finishWorker(this, agent, summary, evidence);
	}

	mergeWorker(worker: string): string {
		return mergeWorker(this, worker);
	}

	overview(agent: string): string {
		return overview(this, agent);
	}

	/** A real raise on the trial's hook bus (hooks.ts). Forum mode only: the other modes raise no hooks (K-6). */
	raise<H extends RaisedHook>(hook: H, fields: HookFields<H>, at: RecordAt): Outcome<H> {
		return this.bus().raise(hook, fields, at);
	}

	/** The trial's hook bus; throws outside forum mode, where no rule is loaded. */
	bus(): HookBus {
		if (this.hooks === null) throw new Error(`no hook is raised in ${this.o.mode} mode (K-6)`);
		return this.hooks;
	}

	/** Stop the trial (limits.ts). */
	stop(rule: string, reason: string, agent = "runtime", tool = "*"): void {
		stop(this, rule, reason, agent, tool);
	}
}
