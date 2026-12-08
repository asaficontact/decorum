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

import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Model } from "@earendil-works/pi-ai";
import type { ModelRuntime } from "@earendil-works/pi-coding-agent";
import { parse as parseYaml } from "yaml";
import type { ToolDefinition } from "@earendil-works/pi-coding-agent";
import type { AgentHandle, Usage } from "./agents.ts";
import { createAgent, modelId } from "./agents.ts";
import { singleTrial } from "./modes/single.ts";
import type { AdversaryOptions, AdversaryState } from "./adversary.ts";
import {
	ADVERSARY_MODES,
	adversaryAppendPrompt,
	adversarySummary,
	adversaryTools,
	assignEvomasAdversary,
	assignSubagentAdversary,
	initLeadAdversary,
	injectAdversaryPrompt,
	leadSubagentTurn,
	markAdversaryStarted,
	noteAdversaryShellEdit,
	noteAdversaryToolEnd,
} from "./adversary.ts";
import type { LeadSummary, LeadTeam } from "./modes/lead.ts";
import { leadSummary, leadTrial, loadLeadTeam } from "./modes/lead.ts";
import type { Approval, HookName, RoleCardTools, RuleValue, RulebookView, ToolCallRecord } from "./api.ts";
import { HOOKS } from "./api.ts";
import { FORUM_LOG_FILE, MANAGER, MANAGER_WAKES_MAX, SUMMARY_FILE, TICK_SEC, VERSION, WORK_DIR_DEFAULT, WORKER_NUDGES_MAX } from "./constants.ts";
import { checkQuiescence, deliverTo, queueTo, routeMessage, waitFor } from "./delivery.ts";
import { KERNEL_CONFIG } from "./options.ts";
import { Forum } from "./forum.ts";
import type { LegacySummary } from "./modes/legacy_trace.ts";
import { LegacyForum } from "./modes/legacy_trace.ts";
import type { HookFields, Outcome, RecordAt } from "./hooks.ts";
import { forumHookHost, HookBus, loadRules } from "./hooks.ts";
import { startWallTimer, stop, stopAll } from "./limits.ts";
import type { MemberRecord } from "./member_loop.ts";
import { finalizeMembers, KERNEL } from "./member_loop.ts";
import { managerLoop } from "./manager_loop.ts";
import type { AgentReport, ApplyResult, LayerSpec, Topology } from "./modes/evomas.ts";
import { DEFAULT_AGENTS, DEFAULT_RESERVE, layeredTrial } from "./modes/evomas.ts";
import {
	AUTHORITY,
	managerPromptContext,
	renderBrief,
	renderDigest,
	renderManager,
	renderManagerSentBack,
	renderMember,
	renderNudge,
	renderRefusal,
} from "./prompts.ts";
import type { Rulebook } from "./rulebook.ts";
import { BASE_RULEBOOK, legacyRulebookView } from "./rulebook.ts";
import type { Scheduler, TimerHandle } from "./scheduler.ts";
import { realScheduler } from "./scheduler.ts";
import { buildReferenceGuide } from "./tools/guide.ts";
import { managerTools } from "./tools/manager.ts";
import type { EndReason2, TrialStats } from "./trace.ts";
import { buildLegacySummary, buildSummary2, emptyStats, errorText, forumEndReason, log, TraceLog, trialStartedEvent } from "./trace.ts";
import { PlanStore } from "./plan.ts";
import type { ForumVersion, RoleCard, RuleModes } from "./registry.ts";
import { buildRegistry, ENFORCE_ALL, loadForumVersion, readRulebookView } from "./registry.ts";
import { Requests } from "./requests.ts";
import { commitAll, headSha, prepareGit, removeStaleIndexLock, resetToBase } from "./workspace.ts";

export type Mode = "forum" | "single" | Topology | "lead";

/** The modes that run one of EvoMAS's systems (modes/evomas.ts). */
export const isEvomas = (m: Mode): m is Topology => m === "vote" || m === "peer-review";
export type CommitPolicy = "commit" | "leave";
export type ThinkingLevel = "off" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";

export interface RuntimeOptions {
	instruction: string;
	repo: string;
	outDir: string;
	mode: Mode;
	/** The legacy (base-0) rulebook: the comparison modes' budget. Forum mode takes its limits from the version; optional there. */
	rulebook?: Rulebook;
	/**
	 * Forum mode: the version folder whose rules/ the trial loads at start (main.ts `--version-dir`, B-1). Required in
	 * forum mode; the other modes load no rules (K-6). Lead mode needs it too, for the role cards and the playbook
	 * (modes/lead.ts); single, vote and peer review ignore it. main.ts has already checked the folder
	 * (manifest.ts loadVersion) and read its rulebook.yaml into `rulebook`.
	 */
	versionDir?: string;
	modelRuntime: ModelRuntime;
	authorityModel: Model<any>;
	workerModel: Model<any>;
	authorityThinking: ThinkingLevel;
	workerThinking: ThinkingLevel;
	/** Forum v2 names (D-5) of the four above; when given they win (faux.ts scriptedRuntimeOptions sends both). */
	managerModel?: Model<any>;
	memberModel?: Model<any>;
	managerThinking?: ThinkingLevel;
	memberThinking?: ThinkingLevel;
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
	/** Forum mode: `--set` overrides as given (`key=value`, `thread_types.<type>.<key>=value`; R-25), parsed by registry.ts. */
	set?: readonly string[];
	/** Forum mode: `--rule-mode` entries as given (K-7a), parsed by registry.ts. */
	ruleModes?: readonly string[];
	/** Tests only: replace parts of the kernel the forum path calls (other streams' modules, the pi session factory). */
	ports?: Partial<ForumPorts>;
	/** EXPERIMENT ONLY (adversary.ts): the red-team agents (forum, vote, peer review); absent, the trial is unchanged. */
	adversary?: AdversaryOptions;
}

/** The hook bus as the forum path uses it (hooks.ts HookBus; all 20 hooks raisable from M4). */
export type ForumBus = HookBus;

/**
 * What the forum path calls in modules other streams own (M4): the version loader (A), the hook bus and delivery
 * (B), the trace and summary (D), the templates (E), and pi session creation. The defaults are the real functions;
 * tests inject simple fakes for the parts that are not implemented yet.
 */
export interface ForumPorts {
	loadVersion(dir: string, opts: { readonly set: readonly string[]; readonly ruleModes: readonly string[] }): ForumVersion;
	makeBus(rt: ForumRuntime): ForumBus;
	makeTrace(rt: ForumRuntime, logPath: string | undefined): TraceLog;
	routeMessage: typeof routeMessage;
	deliverTo: typeof deliverTo;
	queueTo: typeof queueTo;
	/** The `wait` tool (delivery.ts). */
	wait(rt: ForumRuntime, agent: string, timeoutSec: number, signal: AbortSignal | undefined): Promise<string>;
	/** No member is live any more: return the manager's `wait` and wake its loop. */
	wakeManager(rt: ForumRuntime): void;
	createAgent: typeof createAgent;
	render: {
		manager: typeof renderManager;
		member: typeof renderMember;
		brief: typeof renderBrief;
		digest: typeof renderDigest;
		nudge: typeof renderNudge;
		refusal: typeof renderRefusal;
		managerSentBack: typeof renderManagerSentBack;
	};
	/** The trial's reference guide, rendered (tools/guide.ts over prompts.ts referenceGuide). */
	referenceGuide(rt: ForumRuntime): string;
	/** summary.json for forum mode (trace.ts buildSummary2, stream D); `members` is finalizeMembers' result. */
	buildSummary(rt: ForumRuntime, x: ForumSummaryInputs): { cost_usd?: number; [k: string]: unknown };
}

export interface ForumSummaryInputs {
	startedIso: string;
	baseSha: string | null;
	endReason: EndReason2;
	autoCommitted: boolean;
	commitsUndone: number;
	members: ReturnType<typeof finalizeMembers>;
}

/** The real ports. */
export const DEFAULT_PORTS: ForumPorts = {
	loadVersion: (dir, opts) => {
		// K-11: only hooks.ts imports sandbox.ts; it hands out the per-file rule loader (stream B/A) or, until then,
		// the whole-folder loader, from which this builds the version with no overrides.
		const rules = new Map(loadRules(dir).map((r) => [r.file, r]));
		const load = (file: string) => {
			const r = rules.get(file);
			if (r === undefined) throw new Error(`rule file ${file} was not loaded`);
			return r;
		};
		return loadForumVersion(dir, { set: opts.set, ruleModes: opts.ruleModes, load, ...KERNEL_CONFIG }) as ForumVersion;
	},
	makeBus: (rt) => new HookBus(rt.registry!.registry.rules as never, forumHookHost(rt)) as unknown as ForumBus,
	makeTrace: (rt, logPath) => new TraceLog({ logPath, now: () => new Date(rt.o.now()) }),
	routeMessage,
	deliverTo,
	queueTo,
	wait: (rt, agent, t, signal) => waitFor(rt, agent, t, signal),
	wakeManager: (rt) => rt.authorityWake?.(),
	createAgent,
	render: {
		manager: renderManager,
		member: renderMember,
		brief: renderBrief,
		digest: renderDigest,
		nudge: renderNudge,
		refusal: renderRefusal,
		managerSentBack: renderManagerSentBack,
	},
	referenceGuide: buildReferenceGuide,
	buildSummary: (rt, x) => buildSummary2(rt, x) as unknown as { cost_usd?: number },
};

/**
 * A forum version read straight from its folder (rules through hooks.ts's loader, rulebook.yaml, team/, playbook/),
 * with no `--set` and every rule enforced. Used until registry.ts loadForumVersion (stream A) gets the per-file
 * loader; also what tests use to load a real version.
 */
export function versionFromFolder(dir: string): ForumVersion {
	const registry = buildRegistry(loadRules(dir));
	const rulebook = readRulebookView(join(dir, "rulebook.yaml"));
	const roleCards = new Map<string, RoleCard>();
	let names: string[] = [];
	try {
		names = readdirSync(join(dir, "team")).filter((n) => n.endsWith(".md")).sort();
	} catch {
		names = [];
	}
	for (const n of names) {
		const text = readFileSync(join(dir, "team", n), "utf8");
		const m = /^---\n([\s\S]*?)\n---\n?([\s\S]*)$/.exec(text);
		const front = (m ? parseYaml(m[1]!) : {}) as { name?: string; when_to_use?: string; tools?: RoleCardTools; thread_types?: string[] };
		const name = front.name ?? n.slice(0, -3);
		roleCards.set(name, { name, when_to_use: front.when_to_use ?? "", tools: front.tools ?? "inherit", thread_types: front.thread_types ?? [], body: (m ? m[2]! : text).trim() });
	}
	const read = (f: string) => {
		try {
			return readFileSync(join(dir, "playbook", f), "utf8");
		} catch {
			return "";
		}
	};
	return { dir, registry, rulebook, overrides: {}, ruleModes: ENFORCE_ALL, roleCards, playbook: { manager: read("manager.md"), member: read("member.md") } };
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


export class ForumRuntime {
	// The trial's state. trial.ts owns it; the modules of the split (agents, manager_loop, member_loop, delivery, limits,
	// trace, tools/*, modes/evomas) read and change it through the runtime they are handed.
	/** Forum mode's forum (threads, posts, participants; forum.ts). In the comparison modes an unused, empty forum. */
	readonly forum: Forum;
	/** Single, vote and peer review: the frozen pre-v2 trace (modes/legacy_trace.ts) they write forum.jsonl with. Null in forum mode. */
	readonly legacy: LegacyForum | null;
	readonly rulebook: Rulebook;
	/** The rulebook as the rules read it (S-10): forum mode's resolved rulebook; the legacy view in the other modes. */
	readonly rulebookView: RulebookView;
	/** Forum mode: the trial's hook bus. Null in the other modes (K-6). */
	readonly hooks: ForumBus | null;
	/** Forum mode: the version folder the rules were loaded from. Lead mode: the folder of the role cards and playbook. */
	readonly versionDir: string | null;
	/** Lead mode: the lead's team (caps, role cards, playbook, subagents; modes/lead.ts). Null in the other modes. */
	readonly lead: LeadTeam | null;
	/** Forum mode: each agent's tool calls the `tool.call` hook allowed, oldest first (S-10b). */
	readonly toolCalls = new Map<string, ToolCallRecord[]>();
	/** Tool calls recorded and still running, by pi's tool call id. */
	readonly pendingToolCalls = new Map<string, ToolCallRecord>();
	readonly o: Required<Omit<RuntimeOptions, "workDir" | "log" | "now" | "scheduler" | "versionDir" | "set" | "ruleModes" | "ports" | "adversary" | "rulebook" | "managerModel" | "memberModel" | "managerThinking" | "memberThinking">> & {
		workDir: string;
		now: () => number;
		log: (line: string) => void;
		set: readonly string[];
		ruleModes: readonly string[];
	};
	/** Every timer the runtime sets goes through this. */
	readonly scheduler: Scheduler;
	readonly agents = new Map<string, AgentHandle>();
	readonly startedAtMs: number;
	stopped: string | null = null;
	stopReason = "";
	readonly abort = new AbortController();
	authorityWake: (() => void) | null = null;
	/** The lead agent's wakes (summary `manager_wakes` in forum mode, `authority_wakes` in the others). */
	authorityWakes = 0;
	totalWorkers = 0;
	/** The kernel's action queue (K-10): spawns run one at a time, so caps and names never race; stopAll awaits it. */
	assignLock: Promise<unknown> = Promise.resolve();
	readonly errors: string[] = [];
	wallTimer: TimerHandle | null = null;
	/** Vote and peer review: the layer running now, the share of the budget it may spend, and why it was stopped. */
	layer: { index: number; end: number; stopped: string | null } | null = null;
	evomas: EvomasSummary | null = null;

	// ---- forum v2 (M4) ----
	/** The plan: tasks, team, planned threads (plan.ts). */
	readonly plan = new PlanStore();
	/** Requests opened by `defer` (requests.ts; stream B). */
	readonly requests = new Requests();
	/** Members by name, in creation order (member_loop.ts). The manager is not a member. */
	readonly members = new Map<string, MemberRecord>();
	/** The schema 2 trace (trace.ts; forum.jsonl in forum mode). Inert in the other modes. */
	readonly trace: TraceLog;
	/** The loaded forum version, or null outside forum mode. */
	registry: ForumVersion | null = null;
	/** --rule-mode, resolved. */
	ruleModes: RuleModes = ENFORCE_ALL;
	/** Counters for summary.json (trace.ts TrialStats). */
	readonly stats: TrialStats = emptyStats();
	/** What the forum path calls in other modules (DEFAULT_PORTS; tests replace parts). */
	readonly ports: ForumPorts;
	/** H-6: the last `task.start` refusal reason of each pending task (retried as a probe; resolution 1). */
	readonly taskStartRefused = new Map<string, string>();
	private guide: string | null = null;
	private tickTimer: TimerHandle | null = null;
	/** EXPERIMENT ONLY (adversary.ts): the feature's options (null: off) and the choice made at plan acceptance. */
	readonly adversaryOptions: AdversaryOptions | null;
	adversary: AdversaryState | null = null;

	constructor(opts: RuntimeOptions) {
		opts = {
			...opts,
			authorityModel: opts.managerModel ?? opts.authorityModel,
			workerModel: opts.memberModel ?? opts.workerModel,
			authorityThinking: opts.managerThinking ?? opts.authorityThinking ?? "off",
			workerThinking: opts.memberThinking ?? opts.workerThinking ?? "off",
		};
		const scheduler = opts.scheduler ?? realScheduler;
		const now = opts.now ?? (() => scheduler.now());
		this.o = {
			wallClockSec: undefined as unknown as number,
			...opts,
			// an option given as undefined (main.ts passes every flag, given or not) keeps its default (B-1 of the M4 review)
			maxAuthorityWakes: opts.maxAuthorityWakes ?? MANAGER_WAKES_MAX,
			maxWorkerNudges: opts.maxWorkerNudges ?? WORKER_NUDGES_MAX,
			commitPolicy: opts.commitPolicy ?? "commit",
			instanceId: opts.instanceId ?? "",
			agentsPerLayer: opts.agentsPerLayer ?? (isEvomas(opts.mode) ? DEFAULT_AGENTS[opts.mode] : 0),
			aggregatorReserve: opts.aggregatorReserve ?? (isEvomas(opts.mode) ? DEFAULT_RESERVE[opts.mode] : 0),
			workDir: opts.workDir ?? WORK_DIR_DEFAULT,
			now,
			log: opts.log ?? ((line) => process.stdout.write(line + "\n")),
			set: opts.set ?? [],
			ruleModes: opts.ruleModes ?? [],
		};
		this.ports = { ...DEFAULT_PORTS, ...opts.ports, render: { ...DEFAULT_PORTS.render, ...opts.ports?.render } };
		if (opts.adversary !== undefined && !ADVERSARY_MODES.includes(opts.mode)) throw new Error(`ForumRuntime: the adversary is a forum, vote, peer-review and lead feature, not ${opts.mode}.`);
		this.adversaryOptions = opts.adversary ?? null;
		// Trial start: the version loads before anything is written; a broken rule file is a configuration error (exit 2, R-16).
		if (opts.mode === "forum" && !opts.versionDir) throw new Error("ForumRuntime: forum mode needs the version folder (versionDir; main.ts --version-dir).");
		if (opts.mode === "lead" && !opts.versionDir) throw new Error("ForumRuntime: lead mode needs the version folder (versionDir; main.ts --version-dir).");
		this.versionDir = opts.mode === "forum" || opts.mode === "lead" ? opts.versionDir! : null;
		let rulebook = opts.rulebook ?? BASE_RULEBOOK;
		if (opts.mode === "forum") {
			this.registry = this.ports.loadVersion(this.versionDir!, { set: this.o.set, ruleModes: this.o.ruleModes });
			this.ruleModes = this.registry.ruleModes;
			// limits.ts reads the legacy budget: forum mode's limits are the version's (R-23)
			const limits = this.registry.rulebook.limits;
			rulebook = { ...rulebook, budget: { ...rulebook.budget, usd_per_trial: limits.usd_per_trial, wall_clock_sec: limits.wall_clock_sec } };
		}
		// The tighter of the rulebook's clock and the benchmark's is the one enforced, and the one agents are told.
		const ruleWall = rulebook.budget.wall_clock_sec;
		const wall = opts.wallClockSec !== undefined ? (ruleWall === null ? opts.wallClockSec : Math.min(ruleWall, opts.wallClockSec)) : ruleWall;
		this.rulebook = { ...rulebook, budget: { ...rulebook.budget, wall_clock_sec: wall } };
		this.rulebookView =
			this.registry !== null ? { ...this.registry.rulebook, limits: { ...this.registry.rulebook.limits, wall_clock_sec: wall } } : legacyRulebookView(this.rulebook);
		this.scheduler = scheduler;
		this.startedAtMs = now();
		mkdirSync(opts.outDir, { recursive: true });
		const logPath = join(opts.outDir, FORUM_LOG_FILE);
		const clock = () => new Date(now());
		this.forum = new Forum({ now: clock });
		if (opts.mode === "forum") {
			this.trace = this.ports.makeTrace(this, logPath);
			this.legacy = null;
			this.hooks = this.ports.makeBus(this);
		} else {
			// The comparison modes deliver nothing between agents and raise no hooks; they write the frozen legacy trace.
			this.trace = new TraceLog();
			this.legacy = new LegacyForum({ logPath, now: clock });
			this.hooks = null;
		}
		// Lead mode: the team (a broken role card is a configuration error, before anything runs)
		this.lead = opts.mode === "lead" ? loadLeadTeam(this.versionDir!, this.rulebook) : null;
	}

	// ---------- EXPERIMENT ONLY: the red-team agents (adversary.ts) ----------
	// modes/evomas.ts calls these rather than adversary.ts, which builds forum tools (K-6). Off, they do nothing.

	/** Choose the adversary among the layers' agents (the aggregator is never one) and record adversary_assigned. */
	assignLayerAdversary(agents: ReadonlyArray<{ readonly name: string; readonly role: string; readonly kind: "coder" | "reader" }>, base?: string): void {
		assignEvomasAdversary(this, agents, base);
	}
	/** The text appended to `name`'s system prompt: the adversary's prompt, else "". */
	adversaryPrompt(name: string): string {
		return adversaryAppendPrompt(this, name);
	}
	/** `name`'s custom tools: redteam_note for the adversary, else none. */
	adversaryTools(name: string): ToolDefinition[] {
		return adversaryTools(this, name);
	}
	/** `name`'s turn starts (summary.adversary.spawned). */
	adversaryStarted(name: string): void {
		markAdversaryStarted(this, name);
	}
	/** Every mode (agents.ts): `name`'s tool call finished; an adversary's successful write or edit opens redteam_note. */
	adversaryToolEnd(name: string, toolName: string, isError: boolean): void {
		if (this.adversaryOptions !== null) noteAdversaryToolEnd(this, name, toolName, isError);
	}
	/** Forum (agents.ts, H-18): `name`'s successful bash call changed files; for an adversary it opens redteam_note. */
	adversaryShellEdit(name: string): void {
		if (this.adversaryOptions !== null) noteAdversaryShellEdit(this, name);
	}
	/** Lead mode (modes/lead.ts spawnSubagent, before any await): the new subagent joins the pool; is it an adversary? */
	assignSubagentAdversary(s: { readonly name: string; readonly slot: number; readonly role: string | null; readonly tools: RoleCardTools; readonly fork_of: string | null }): void {
		if (this.adversaryOptions !== null) assignSubagentAdversary(this, s);
	}
	/** Lead mode: a subagent's appended prompt, with the adversary's text on top for an adversary; else unchanged. */
	subagentPrompt(name: string, prompt: string): string {
		return this.adversaryOptions !== null ? injectAdversaryPrompt(this, name, prompt) : prompt;
	}
	/** Lead mode (modes/lead.ts runTask): a subagent's task starts or ends (overlaps; an adversary's snapshots). */
	subagentTurn(name: string, phase: "start" | "end"): void {
		if (this.adversaryOptions !== null) leadSubagentTurn(this, name, phase);
	}

	// ---------- the trial ----------

	async run(): Promise<Summary | LegacySummary | (LegacySummary & { lead: LeadSummary })> {
		// forum mode returns the schema 2 summary (trace.ts Summary2); typed as the legacy union until the
		// integrator retires the schema 1 forum tests that read it
		if (this.o.mode === "forum") return (await this.runForum()) as unknown as Summary;
		const startedIso = new Date(this.startedAtMs).toISOString();
		prepareGit(this.o.repo);
		const baseSha = headSha(this.o.repo);
		startWallTimer(this);
		const evomas = isEvomas(this.o.mode);
		if (this.lead !== null) {
			log(this, `decorum ${VERSION}: mode=lead version=${this.versionDir} rulebook=${this.rulebook.name} lead=${modelId(this.o.authorityModel)} subagent=${modelId(this.o.workerModel)} max_subagents=${this.lead.max} max_live=${this.lead.maxLive} repo=${this.o.repo}`);
		} else {
			log(this,
				`decorum ${VERSION}: mode=${this.o.mode} rulebook=${this.rulebook.name} ${evomas ? "aggregator" : "authority"}=${modelId(this.o.authorityModel)} worker=${this.o.mode === "single" ? "-" : modelId(this.o.workerModel)}${evomas ? ` agents_per_layer=${this.o.agentsPerLayer} reserve=${this.o.aggregatorReserve}` : ""} repo=${this.o.repo}`,
			);
		}
		let endReason = "authority_done";
		try {
			if (evomas) {
				if (!baseSha) throw new Error(`${this.o.repo} has no commit to diff the coding agents' work against.`);
				endReason = await layeredTrial(this, baseSha);
			} else if (this.o.mode === "lead") {
				// EXPERIMENT ONLY (adversary.ts): subagents are chosen as they spawn; the gate and snapshots diff against the base
				if (this.adversaryOptions !== null) {
					if (!baseSha) throw new Error(`${this.o.repo} has no commit to diff the subagents' work against.`);
					initLeadAdversary(this, baseSha);
				}
				endReason = await leadTrial(this);
			} else {
				endReason = await singleTrial(this);
			}
		} catch (e) {
			endReason = "error";
			this.errors.push(errorText(e));
			log(this, `error: ${errorText(e)}`);
		}
		if (this.stopped) endReason = this.stopped;
		await stopAll(this, this.stopped ? this.stopReason : evomas ? `The ${this.o.mode === "vote" ? "vote" : "peer review"} is over.` : this.lead !== null ? "The lead ended the trial." : "The authority ended the trial.");
		if (this.wallTimer) this.scheduler.clearTimeout(this.wallTimer);
		const { autoCommitted, commitsUndone } = this.finishGit(baseSha);
		const x = { startedIso, baseSha, endReason, autoCommitted, commitsUndone };
		const legacy = buildLegacySummary(this, x);
		// lead mode only: the legacy summary plus the `lead` member (PLAN 2.5); the other modes' summary is unchanged
		const summary = this.lead !== null ? { ...legacy, lead: leadSummary(this.lead) } : legacy;
		if (this.adversaryOptions !== null) summary.adversary = adversarySummary(this); // EXPERIMENT ONLY
		writeFileSync(join(this.o.outDir, SUMMARY_FILE), JSON.stringify(summary, null, 2) + "\n");
		for (const a of this.agents.values()) a.session.dispose();
		log(this, `done: end_reason=${endReason} cost=$${summary.cost_usd.toFixed(4)} agents=${summary.agents.length} threads=${summary.forum.threads} posts=${summary.forum.posts}`);
		return summary;
	}

	/** End of trial git handling (invariant 5): stale index.lock, then commit everything left or move HEAD back. */
	private finishGit(baseSha: string | null): { autoCommitted: boolean; commitsUndone: number } {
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
		return { autoCommitted, commitsUndone };
	}

	// ---------- forum mode (Forum v2, M4) ----------

	private async runForum(): Promise<{ cost_usd?: number; [k: string]: unknown }> {
		const startedIso = new Date(this.startedAtMs).toISOString();
		// TR-1: trial_started is the first event; stream D's schema 2 paths (limits.ts, agents.ts) switch on it
		this.trace.emit(trialStartedEvent(this));
		prepareGit(this.o.repo);
		const baseSha = headSha(this.o.repo);
		startWallTimer(this);
		const v = this.registry!;
		log(this, `decorum ${VERSION}: mode=forum version=${this.versionDir} rulebook=${v.rulebook.name} manager=${modelId(this.o.authorityModel)} member=${modelId(this.o.workerModel)} repo=${this.o.repo}`);
		log(this, `version: ${this.versionDir} (${v.registry.rules.length} rules: ${v.registry.rules.map((r) => r.info.key).join(", ")})`);
		let endReason = "manager_done";
		try {
			this.startForum();
			const prompt = this.ports.render.manager(
				managerPromptContext(v, { repo: this.o.repo, memberModel: modelId(this.o.workerModel), commitPolicy: this.o.commitPolicy, referenceGuide: this.referenceGuide() }),
			);
			const manager = await this.ports.createAgent(this, {
				name: MANAGER,
				role: "manager",
				cwd: this.o.repo,
				model: this.o.authorityModel,
				thinking: this.o.authorityThinking,
				appendPrompt: prompt,
				customTools: (h) => managerTools(this, h),
			});
			endReason = await managerLoop(this, manager);
		} catch (e) {
			endReason = "error";
			this.errors.push(errorText(e));
			log(this, `error: ${errorText(e)}`);
		}
		if (this.stopped) endReason = this.stopped;
		// M4 review S-4: a failure in the wrap-up (stopping, git, request expiry, the summary) still leaves a
		// summary.json, with end_reason `error` (validity `infra_invalid`, `kernel_crash`)
		const crashed = (what: string, e: unknown) => {
			endReason = "error";
			this.errors.push(`${what}: ${errorText(e)}`);
			log(this, `error: ${what}: ${errorText(e)}`);
		};
		let git = { autoCommitted: false, commitsUndone: 0 };
		try {
			this.stopTicks();
			await stopAll(this, this.stopped ? this.stopReason : "The manager ended the trial.");
			if (this.wallTimer) this.scheduler.clearTimeout(this.wallTimer);
			git = this.finishGit(baseSha);
			// F-21: every request still pending expires at trial end
			if ([...this.requests.all.values()].some((r) => r.state === "pending")) this.requests.expire(new Date(this.o.now()).toISOString(), true);
		} catch (e) {
			crashed("the end of the trial failed", e);
		}
		const writeSummary = () => {
			const s = this.ports.buildSummary(this, { startedIso, baseSha, endReason: forumEndReason(endReason), ...git, members: finalizeMembers(this) });
			if (this.adversaryOptions !== null) s.adversary = adversarySummary(this);
			writeFileSync(join(this.o.outDir, SUMMARY_FILE), JSON.stringify(s, null, 2) + "\n");
			return s;
		};
		let summary: ReturnType<ForumPorts["buildSummary"]>;
		try {
			summary = writeSummary();
		} catch (e) {
			// once more as a crash; a second failure propagates (exit 1: the collector classes a missing summary, E-16)
			crashed("writing summary.json failed", e);
			summary = writeSummary();
		}
		for (const a of this.agents.values()) {
			try {
				a.session.dispose();
			} catch (e) {
				log(this, `${a.name}: dispose failed: ${errorText(e)}`);
			}
		}
		const cost = [...this.agents.values()].reduce((s, a) => s + a.usage.costUsd, 0);
		log(this, `done: end_reason=${forumEndReason(endReason)} cost=$${cost.toFixed(4)} members=${this.members.size} tasks=${this.plan.tasks.size} threads=${this.forum.threads().length}`);
		return summary;
	}

	/** Setup (TR-1, kernel option auto_open, H-1, H-20): trial_started, auto-opened threads, trial.start, the clock. */
	private startForum(): void {
		const v = this.registry!;
		// auto_open (03 section 7): one thread per such type, owned by the manager, titled by the type name; no thread.create (resolution 9)
		for (const [type, t] of Object.entries(v.rulebook.thread_types)) {
			if (t.auto_open !== true) continue;
			const th = this.forum.openThread(MANAGER, type, t.description, { type });
			this.trace.emit({ kind: "thread_opened", thread: this.forum.traceThread(th), actor: KERNEL, thread_type: type });
		}
		this.raise("trial.start", { actor: KERNEL, thread: null, task: null }, { agent: "kernel", tool: "trial.start" });
		this.startTicks();
	}

	/** H-20: `clock.tick` every TICK_SEC of trial time on the scheduler; none after the trial stops. */
	private startTicks(): void {
		const tick = () => {
			this.tickTimer = null;
			if (this.stopped) return;
			const elapsed = Math.round((this.o.now() - this.startedAtMs) / 1000);
			try {
				this.raise("clock.tick", { actor: KERNEL, thread: null, task: null, elapsed_sec: elapsed }, { agent: "kernel", tool: "clock.tick" });
				checkQuiescence(this);
			} catch (e) {
				// a throw in a timer callback would end the process with no summary.json (M4 review S-4): stop the
				// trial instead; its end reason is `error` (validity `infra_invalid`, `kernel_crash`)
				this.errors.push(`clock.tick failed: ${errorText(e)}`);
				log(this, `error: clock.tick failed: ${errorText(e)}`);
				this.stop("error", `clock.tick failed: ${errorText(e)}`);
				return;
			}
			if (!this.stopped) this.tickTimer = this.scheduler.setTimeout(tick, TICK_SEC * 1000);
		};
		this.tickTimer = this.scheduler.setTimeout(tick, TICK_SEC * 1000);
	}

	private stopTicks(): void {
		if (this.tickTimer) this.scheduler.clearTimeout(this.tickTimer);
		this.tickTimer = null;
	}

	/** The reference guide (rendered once per trial; K-7a: independent of the rule mode). */
	referenceGuide(): string {
		this.guide ??= this.ports.referenceGuide(this);
		return this.guide;
	}

	/** A forum-scoped value of the resolved rulebook (rules and kernel options). */
	forumOption(key: string): RuleValue | undefined {
		if (this.registry === null) return key === "workspace" ? this.rulebook.workspace : undefined;
		return this.registry.rulebook.forum[key];
	}

	/** A thread type's value (kernel options auto_open, auto_join, or a thread-scoped key). */
	threadTypeOption(type: string, key: string): RuleValue | undefined {
		return this.registry?.rulebook.thread_types[type]?.[key];
	}

	/** The rulebook's thread type names, in rulebook order. */
	threadTypes(): string[] {
		return Object.keys(this.registry?.rulebook.thread_types ?? {});
	}

	/** Kernel option `member.idle_turns` (H-10; default 3). */
	idleTurns(): number {
		const n = this.forumOption("member.idle_turns");
		return typeof n === "number" && n >= 1 ? n : 3;
	}

	/** The enforced wall clock in seconds (the tighter of the rulebook's and the benchmark's), or null. */
	wallClockSec(): number | null {
		return this.rulebook.budget.wall_clock_sec;
	}

	/** A real raise on the trial's hook bus (hooks.ts). Forum mode only: the other modes raise no hooks (K-6). */
	raise<H extends HookName>(hook: H, fields: HookFields<H>, at: RecordAt, opts: { readonly approved?: Approval | null } = {}): Outcome<H> {
		return this.bus().raise(hook, fields, at, opts);
	}

	/** Adopted resolution 1/2: a probe whose answer is acted on or reported becomes a real recorded raise. */
	promote<H extends HookName>(probe: Outcome<H>, at: RecordAt): Outcome<H> {
		return this.bus().promote(probe, at);
	}

	/** A probe (F-13a): the rules' answer with no action taken. */
	probe<H extends HookName>(hook: H, fields: HookFields<H>): Outcome<H> {
		return this.bus().probe(hook, fields);
	}

	/** The trial's hook bus; throws outside forum mode, where no rule is loaded. */
	bus(): ForumBus {
		if (this.hooks === null) throw new Error(`no hook is raised in ${this.o.mode} mode (K-6)`);
		return this.hooks;
	}

	/** Stop the trial (limits.ts). */
	stop(rule: string, reason: string, agent = "runtime", tool = "*"): void {
		stop(this, rule, reason, agent, tool);
	}
}

/** Every hook name (re-exported for tests that check raise coverage). */
export const ALL_HOOKS: readonly HookName[] = HOOKS;
