// What each forum agent is told: the decorum/prompts/*.md.j2 templates, appended to pi's own coding-agent system
// prompt, so every agent keeps pi's tool guidance. The base-0 forum prompts (authoritySystemPrompt,
// workerSystemPrompt, describeRules) went with forum mode's switch to v2 (M4, W4.17). The comparison modes' prompts
// live in modes/evomas.ts (single mode has none) and carry no marker.

import type { Describe, Enforcement, RuleValue, RulebookView, Scope } from "./api.ts";
import { agentMarker, LEAD, leadMarker, MANAGER } from "./constants.ts";
import type { Playbook, RoleCard } from "./registry.ts";
import { PROMPTS_DIR, TemplateEnv } from "./templates.ts";
import type { CommitPolicy } from "./trial.ts";

export const AUTHORITY = "authority";

// =========================================================================================================
// Forum v2 prompts (W2.1, W2.2, W2.4, W4.17; P1 04 sections 1.5 and 2). Each render* renders one
// decorum/prompts/<name>.md.j2 through templates.ts: the context is checked against the template's @var header
// first (TP-3: a missing, extra or mistyped variable throws and names it), then rendered with the TP-2
// environment and trimmed at the end. Context types mirror the headers exactly; the templates are the authority.
// AUTHORITY is the comparison modes' lead agent name.
// =========================================================================================================

/** One rule or kernel option line of the reference guide. */
export interface GuideRuleLine {
	readonly key: string;
	/** The YAML scalar text of the value (`false`, `3`, `null`, `self`). */
	readonly value: string;
	readonly enforcement: "prevented" | "detected" | "prompt" | "kernel";
	/** The `describe` sentence for that value; null only under the P2 `silent` mode. */
	readonly sentence: string | null;
}

/** One forum tool as the reference guide lists it. */
export interface GuideTool {
	readonly name: string;
	/** The parameter list as written in 04 section 1 (`thread, text, kind?`). */
	readonly args: string;
	readonly who: "all" | "manager" | "member";
	/** One sentence on what it does. */
	readonly line: string;
}

/** reference_guide.md.j2. Built from the version's rules and kernel options only, never from --rule-mode (K-7a). */
export interface ReferenceGuideContext {
	readonly rulebook_name: string;
	readonly forum_rules: readonly GuideRuleLine[];
	readonly thread_types: readonly { readonly name: string; readonly description: string; readonly rules: readonly GuideRuleLine[] }[];
	readonly tools: readonly GuideTool[];
	readonly limits_of_enforcement: readonly string[];
	readonly limits: string;
	readonly norms: string;
}

/** manager.md.j2. */
export interface ManagerPromptContext {
	readonly repo: string;
	readonly member_model: string;
	readonly commit_policy: CommitPolicy;
	readonly thread_types: readonly { readonly name: string }[];
	readonly role_cards: readonly { readonly name: string; readonly when_to_use: string }[];
	readonly playbook: string;
	readonly reference_guide: string;
}

/** member.md.j2. */
export interface MemberPromptContext {
	readonly name: string;
	readonly persona: string | null;
	readonly role_card: { readonly name: string; readonly tools: "inherit" | "no_edit" } | null;
	readonly cwd: string;
	readonly branch: string | null;
	readonly commit_policy: CommitPolicy;
	readonly playbook: string;
	readonly reference_guide: string;
}

/** brief.md.j2. */
export interface BriefContext {
	readonly task: {
		readonly id: string;
		readonly title: string;
		readonly goal: string;
		readonly instructions: string;
		readonly files: readonly string[];
		readonly labels: readonly string[];
		readonly depends_on: readonly { readonly id: string; readonly title: string; readonly state: string; readonly summary: string | null }[];
	};
	readonly thread: { readonly id: string; readonly type: string } | null;
	readonly collaborators: readonly string[];
	readonly manager: string;
}

/** digest.md.j2. */
export interface DigestContext {
	readonly lines: readonly string[];
	readonly status: string | null;
}

/** nudge.md.j2. */
export interface NudgeContext {
	readonly task: { readonly id: string; readonly title: string };
	readonly consecutive: number;
}

/** refusal.md.j2. */
export interface RefusalContext {
	readonly rule: string;
	readonly reason: string;
}

/** manager_sent_back.md.j2. */
export interface ManagerSentBackContext {
	readonly reason: string;
}

/** lead.md.j2 (lead mode, Evolver_prompt PLAN 2.4). */
export interface LeadPromptContext {
	readonly max_subagents: number;
	readonly max_live: number;
	readonly roles: readonly { readonly name: string; readonly when_to_use: string; readonly tools: "inherit" | "no_edit" }[];
	readonly playbook: string;
}

/** subagent.md.j2 (lead mode, Evolver_prompt PLAN 2.2). */
export interface SubagentPromptContext {
	readonly name: string;
	readonly role: { readonly name: string; readonly tools: "inherit" | "no_edit"; readonly body: string } | null;
	readonly playbook: string;
}

// ---------------------------------------------------------------------------------------------------------
// The environment: one per process, and a process runs one trial (TP-2). Tests may pass their own.

let defaultEnv: TemplateEnv | null = null;
/** The TP-2 environment over decorum/prompts, created on first use. */
export function promptEnv(): TemplateEnv {
	defaultEnv ??= new TemplateEnv(PROMPTS_DIR);
	return defaultEnv;
}

/** The manager's system prompt (appended to pi's), ending with the TP-10 marker (constants.ts agentMarker). */
export function renderManager(ctx: ManagerPromptContext, env: TemplateEnv = promptEnv()): string {
	return withMarker(env.render("manager.md.j2", ctx), agentMarker(MANAGER, "manager"));
}
/** A member's system prompt, ending with the TP-10 marker. */
export function renderMember(ctx: MemberPromptContext, env: TemplateEnv = promptEnv()): string {
	return withMarker(env.render("member.md.j2", ctx), agentMarker(ctx.name, "member"));
}
/** The reference guide (passed as text into the manager and member prompts). */
export function renderReferenceGuide(ctx: ReferenceGuideContext, env: TemplateEnv = promptEnv()): string {
	return env.render("reference_guide.md.j2", ctx);
}
/** A member's prompt when one of its tasks starts. */
export function renderBrief(ctx: BriefContext, env: TemplateEnv = promptEnv()): string {
	return env.render("brief.md.j2", ctx);
}
/** Messages delivered to an agent; `lines` are formatted with `digestLine` (04 section 1.5) and never empty. */
export function renderDigest(ctx: DigestContext, env: TemplateEnv = promptEnv()): string {
	if (ctx.lines.length === 0) throw new Error("digest.md.j2: lines is empty (a digest carries at least one line)");
	return env.render("digest.md.j2", ctx);
}
/** The kernel's re-prompt to an idle member (H-10). */
export function renderNudge(ctx: NudgeContext, env: TemplateEnv = promptEnv()): string {
	return env.render("nudge.md.j2", ctx);
}
/** A refused action's tool error, `Refused by the rulebook (<rule key>): <reason>` (T-2). */
export function renderRefusal(ctx: RefusalContext, env: TemplateEnv = promptEnv()): string {
	return env.render("refusal.md.j2", ctx);
}
/** The re-prompt to the manager when `trial.end` is refused (H-2). `reason` is a renderRefusal text. */
export function renderManagerSentBack(ctx: ManagerSentBackContext, env: TemplateEnv = promptEnv()): string {
	return env.render("manager_sent_back.md.j2", ctx);
}

/** The lead's system prompt in lead mode (the fixed frame, then playbook/lead.md), ending with the lead-mode marker. */
export function renderLead(ctx: LeadPromptContext, env: TemplateEnv = promptEnv()): string {
	return withMarker(env.render("lead.md.j2", ctx), leadMarker(LEAD, "lead"));
}
/** A subagent's system prompt in lead mode, ending with the lead-mode marker. */
export function renderSubagent(ctx: SubagentPromptContext, env: TemplateEnv = promptEnv()): string {
	return withMarker(env.render("subagent.md.j2", ctx), leadMarker(ctx.name, "subagent"));
}

/** TP-10: the manager and member templates end with the marker line; a template that lost it is a start-up error. */
function withMarker(text: string, marker: string): string {
	if (!text.endsWith(`\n${marker}`)) throw new Error(`a forum system prompt must end with the marker line ${marker} (TP-10)`);
	return text;
}

// ---------------------------------------------------------------------------------------------------------
// Digest lines (04 section 1.5): what an agent is told when things happen to it. B (delivery) and C (tools,
// member loop) build InboxItems from these; renderDigest wraps them.

export const digestLine = {
	/** `[T2] m1: <text>` */
	post: (thread: string, author: string, text: string): string => `[${thread}] ${author}: ${text}`,
	/** `[K3] assigned to you by manager` */
	taskAssigned: (task: string, by: string): string => `[${task}] assigned to you by ${by}`,
	/** `[K3] closed by m1: <summary>`, then `Evidence: ...` on the next line when given. */
	taskClosed: (task: string, by: string, summary: string, evidence?: string | null): string =>
		`[${task}] closed by ${by}: ${summary}${evidence ? `\nEvidence: ${evidence}` : ""}`,
	/** `[K3] m2 stopped without closing it: <last text>` */
	taskStalled: (task: string, member: string, lastText: string): string => `[${task}] ${member} stopped without closing it: ${lastText}`,
	/** `[K3] reopened by manager: <reason>` */
	taskReopened: (task: string, by: string, reason: string): string => `[${task}] reopened by ${by}: ${reason}`,
	/** `[R1] m2 asks to <action>. Rule: <rule key>. Answer with decide.` */
	request: (request: string, requester: string, action: string, rule: string): string =>
		`[${request}] ${requester} asks to ${action}. Rule: ${rule}. Answer with decide.`,
	/** `[R1] approved by manager` */
	requestApproved: (request: string, by: string): string => `[${request}] approved by ${by}`,
	/** `[R1] rejected: <note>` (`[R1] rejected` without a note) */
	requestRejected: (request: string, note?: string | null): string => `[${request}] rejected${note ? `: ${note}` : ""}`,
	/** `[R1] expired` */
	requestExpired: (request: string): string => `[${request}] expired`,
	/** `[R1] approved, then refused: <reason>` (the approved re-raise was refused, F-19) */
	requestApprovedThenRefused: (request: string, reason: string): string => `[${request}] approved, then refused: ${reason}`,
	/** `[rule <key>] <text>` */
	notification: (rule: string, text: string): string => `[rule ${rule}] ${text}`,
	/** `[T2] closed by manager: <summary>` */
	threadClosed: (thread: string, by: string, summary: string): string => `[${thread}] closed by ${by}: ${summary}`,
	/** `You were mentioned in T4, which you may not read.` (F-29) */
	mentionWithoutRead: (thread: string): string => `You were mentioned in ${thread}, which you may not read.`,
} as const;

// ---------------------------------------------------------------------------------------------------------
// The tools as the reference guide lists them (04 section 1). The kernel owns these one-liners; the tools'
// own descriptions (tools/*) may say more. Fixed kernel order: the shared tools, then the manager's, then the
// members'. merge_member exists only under `workspace: isolated` (T-1).

export const FORUM_TOOLS: readonly GuideTool[] = [
	{ name: "post", args: "thread, text, kind?", who: "all", line: "Write a post in a thread; kind is note (the default), question, answer, objection, approval or decision." },
	{ name: "read_thread", args: "thread", who: "all", line: "Show a thread's header (id, title, type, status, owner, participants, tasks, goal) and every post." },
	{ name: "list_threads", args: "", who: "all", line: "One line per thread: id, title, type, status, owner, participants, posts, and posts you have not been sent; then the member status line." },
	{ name: "list_tasks", args: "", who: "all", line: "One line per task: id, title, state, owner, collaborators, open dependencies, thread; then the pending requests that involve you." },
	{ name: "open_thread", args: "type, title, goal, tasks?", who: "all", line: "Open a thread of one of the rulebook's thread types, linked to the given tasks; you own it." },
	{ name: "join_thread", args: "thread", who: "all", line: "Become a participant of a thread." },
	{ name: "wait", args: "timeout_sec", who: "all", line: "Wait for messages for you (10 to 1800 seconds, default 600); returns the messages, or the timeout with the member status line." },
	{ name: "close_task", args: "task, summary, evidence?", who: "all", line: "Close a task with a summary and, optionally, evidence: the commands run to check the work and what they printed." },
	{ name: "submit_plan", args: "tasks, team, threads?", who: "manager", line: "Submit the plan, once: tasks (ids K1, K2, ... in list order), team entries and threads; all of it is accepted or none, with every refusal listed." },
	{ name: "amend_plan", args: "add_tasks, update_tasks, cancel_tasks, add_members", who: "manager", line: "Change the plan; each change is decided on its own and the result lists each outcome." },
	{ name: "assign_task", args: "task, owner, collaborators?, instructions?", who: "manager", line: "Set the owner of a pending, stalled or in-progress task, with collaborators or new instructions." },
	{ name: "reopen_task", args: "task, reason", who: "manager", line: "Send a task back to pending with its owner, who is told the reason." },
	{ name: "close_thread", args: "thread, summary", who: "manager", line: "Close a thread with a summary; its tasks stay as they are." },
	{ name: "decide", args: "request, decision, note?", who: "manager", line: "Approve or reject a pending request; on approval the action happens as requested, unless a rule now refuses it." },
	{ name: "merge_member", args: "member", who: "manager", line: "Merge a member's branch into your checkout; on a conflict the merge is left for you to resolve with git." },
	{ name: "claim_task", args: "task", who: "member", line: "Take a pending task that has no owner." },
	{ name: "propose_task", args: "title, goal, depends_on, files", who: "member", line: "Add a task to the plan, with no owner." },
];

/** The tools present in a trial: every forum tool, merge_member only when `isolated` (T-1). */
export function forumTools(isolated: boolean): GuideTool[] {
	return FORUM_TOOLS.filter((t) => isolated || t.name !== "merge_member");
}

/** A limits-of-enforcement sentence for the kernel to pass once shell-edit detection (H-18, W4.23) is on. */
export const SHELL_EDIT_DETECTION_SENTENCE =
	"After each shell command the kernel compares git status from before and after it, so a rule may learn which files changed and send notices; it cannot undo the change.";

// ---------------------------------------------------------------------------------------------------------
// Building the contexts from a loaded version (registry.ts ForumVersion, A)

/** A rule as the guide needs it (sandbox.ts SandboxRule satisfies this). */
export interface GuideRule {
	readonly info: { readonly key: string; readonly scope: readonly Scope[]; readonly enforcement: Enforcement };
	describe(value: RuleValue): string;
}

/** A kernel option as the guide needs it (options.ts declares `describe` like a rule's, 03 section 7). */
export interface GuideOption {
	readonly key: string;
	readonly describe: Describe;
}

/** What the reference guide is built from. A ForumVersion<SandboxRule> spread with `options` fits. */
export interface GuideSource {
	/** The resolved rulebook (complete, `--set` applied). Its key order is the guide's line order. */
	readonly rulebook: RulebookView;
	readonly registry: { readonly rules: readonly GuideRule[] };
	/** The kernel options (options.ts). */
	readonly options: readonly GuideOption[];
	/** The limits the trial enforces (the launcher may tighten the rulebook's, R-23); default: the rulebook's. */
	readonly limits?: RulebookView["limits"];
	/** Sentences added to the fixed limits-of-enforcement paragraph (SHELL_EDIT_DETECTION_SENTENCE once H-18 runs). */
	readonly limitsOfEnforcement?: readonly string[];
}

const THREAD_TYPE_FIELDS = new Set(["description"]);

/**
 * The reference guide's context (TP-5): one line per active key with its value, enforcement class and describe
 * sentence; forum keys in rulebook order, then each thread type in rulebook order with every key set under it.
 * Takes no rule mode, so the guide is byte-identical under every --rule-mode (K-7a, Q-M4-6). Throws when the
 * rulebook names a key that is neither a rule nor an option, or misses a rule key (the rulebook must be complete).
 */
export function buildReferenceGuideContext(src: GuideSource): ReferenceGuideContext {
	const rules = new Map(src.registry.rules.map((r) => [r.info.key, r]));
	const options = new Map(src.options.map((o) => [o.key, o]));
	const line = (where: string, key: string, value: RuleValue): GuideRuleLine => {
		const rule = rules.get(key);
		if (rule !== undefined) return { key, value: scalarText(value), enforcement: rule.info.enforcement, sentence: rule.describe(value) };
		const option = options.get(key);
		if (option !== undefined) return { key, value: scalarText(value), enforcement: "kernel", sentence: describeWith(option.describe, value, `${where}.${key}`) };
		throw new Error(`reference guide: ${where}.${key} is neither a rule nor a kernel option`);
	};
	const rb = src.rulebook;
	for (const r of src.registry.rules) {
		if (r.info.scope.includes("forum") && !Object.hasOwn(rb.forum, r.info.key)) throw new Error(`reference guide: forum.${r.info.key} is missing from the rulebook`);
		if (!r.info.scope.includes("forum"))
			for (const [t, values] of Object.entries(rb.thread_types))
				if (!Object.hasOwn(values, r.info.key)) throw new Error(`reference guide: thread_types.${t}.${r.info.key} is missing from the rulebook`);
	}
	return {
		rulebook_name: rb.name,
		forum_rules: Object.entries(rb.forum).map(([k, v]) => line("forum", k, v)),
		thread_types: Object.entries(rb.thread_types).map(([name, values]) => ({
			name,
			description: values.description,
			rules: Object.entries(values)
				.filter(([k]) => !THREAD_TYPE_FIELDS.has(k))
				.map(([k, v]) => line(`thread_types.${name}`, k, v)),
		})),
		tools: forumTools(rb.forum["workspace"] === "isolated"),
		limits_of_enforcement: [...(src.limitsOfEnforcement ?? [])],
		limits: limitsText(src.limits ?? rb.limits),
		norms: rb.norms.trim(),
	};
}

/** The reference guide of a version, rendered. */
export function referenceGuide(src: GuideSource, env: TemplateEnv = promptEnv()): string {
	return renderReferenceGuide(buildReferenceGuideContext(src), env);
}

function describeWith(d: Describe, value: RuleValue, where: string): string {
	const s = typeof d === "function" ? d(value) : d[String(value)];
	if (typeof s !== "string" || s.length === 0) throw new Error(`reference guide: ${where} has no describe sentence for ${JSON.stringify(value)}`);
	return s;
}

/** The YAML scalar text of a value: `false`, `3`, `null`, `self`; an object value as a YAML flow mapping. */
export function scalarText(value: RuleValue): string {
	if (value !== null && typeof value === "object")
		return `{${Object.entries(value)
			.map(([k, v]) => `${k}: ${scalarText(v)}`)
			.join(", ")}}`;
	return value === null ? "null" : String(value);
}

/** The trial limits in words. */
export function limitsText(l: RulebookView["limits"]): string {
	const usd = l.usd_per_trial === null ? null : `spent $${Number.isInteger(l.usd_per_trial) ? l.usd_per_trial : l.usd_per_trial.toFixed(2)} on model calls`;
	const wall = l.wall_clock_sec === null ? null : `run for ${l.wall_clock_sec} seconds`;
	if (usd && wall) return `The trial stops when it has ${usd} or ${wall}, whichever comes first.`;
	if (usd || wall) return `The trial stops when it has ${usd ?? wall}.`;
	return "The trial has no spend or time limit.";
}

/** What the manager and member contexts need of a loaded version (registry.ts ForumVersion fits). */
export interface PromptVersion {
	readonly rulebook: RulebookView;
	readonly roleCards: ReadonlyMap<string, RoleCard>;
	readonly playbook: Playbook;
}

/** manager.md.j2's context: thread types in rulebook order, role cards in name order, the manager playbook. */
export function managerPromptContext(
	v: PromptVersion,
	o: { readonly repo: string; readonly memberModel: string; readonly commitPolicy: CommitPolicy; readonly referenceGuide: string },
): ManagerPromptContext {
	return {
		repo: o.repo,
		member_model: o.memberModel,
		commit_policy: o.commitPolicy,
		thread_types: Object.keys(v.rulebook.thread_types).map((name) => ({ name })),
		role_cards: [...v.roleCards.values()].sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0)).map((c) => ({ name: c.name, when_to_use: c.when_to_use })),
		playbook: v.playbook.manager.trimEnd(),
		reference_guide: o.referenceGuide,
	};
}

/**
 * member.md.j2's context. `persona` is the plan's persona for this member, `roleCard` the card it names (C-7):
 * the persona shown is the plan's, else the card's body, else none. An unknown card name throws.
 */
export function memberPromptContext(
	v: PromptVersion,
	o: {
		readonly name: string;
		readonly persona: string | null;
		readonly roleCard: string | null;
		readonly cwd: string;
		readonly branch: string | null;
		readonly commitPolicy: CommitPolicy;
		readonly referenceGuide: string;
	},
): MemberPromptContext {
	const card = o.roleCard === null ? null : v.roleCards.get(o.roleCard);
	if (card === undefined) throw new Error(`member ${o.name}: unknown role card ${JSON.stringify(o.roleCard)}`);
	const persona = o.persona?.trim() || card?.body.trim() || null;
	return {
		name: o.name,
		persona,
		role_card: card === null ? null : { name: card.name, tools: card.tools },
		cwd: o.cwd,
		branch: o.branch,
		commit_policy: o.commitPolicy,
		playbook: v.playbook.member.trimEnd(),
		reference_guide: o.referenceGuide,
	};
}
