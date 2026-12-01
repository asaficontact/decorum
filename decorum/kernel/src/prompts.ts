// What each agent is told. These are appended to pi's own coding-agent system prompt, so every agent keeps
// pi's tool guidance. The authority's section makes it the manager of its own team (approved by Tawab,
// 2026-10-27, from the proposal at /decorum/prompt-proposal/; sources: Anthropic's research lead prompt,
// Magentic-One's progress ledger, Claude Code agent teams, Cognition 2026, MAST arXiv 2503.13657). The worker's
// section is a short working agreement. Lines that depend on a rule's value are chosen here; the rules themselves
// are appended in plain words by describeRules.

import type { Assignment, ForumEvent, Thread } from "./forum.ts";
import { formatEvent } from "./forum.ts";
import type { Rulebook } from "./rulebook.ts";
import { describeRules, workerRange } from "./rulebook.ts";
import type { Describe, Enforcement, RuleValue, RulebookView, Scope } from "./api.ts";
import { agentMarker, MANAGER } from "./constants.ts";
import type { Playbook, RoleCard } from "./registry.ts";
import { PROMPTS_DIR, TemplateEnv } from "./templates.ts";
import type { CommitPolicy } from "./trial.ts";

export const AUTHORITY = "authority";

export function authoritySystemPrompt(rb: Rulebook, opts: { repo: string; workerModel: string; commitPolicy?: CommitPolicy }): string {
	const isolated = rb.workspace === "isolated";
	const manager = rb.authority === "manager";
	const leave = opts.commitPolicy === "leave";
	const deliver = leave ? "and hand over the result" : "and commit the result";
	const teamSize = rb.budget.min_workers_total > 0 || rb.budget.max_workers_total !== null ? workerRange(rb) : "usually 2 to 4";
	const role = manager
		? `You are the manager, not an implementer: you read the code, plan, write the briefs, follow the work, verify it, ${deliver}. You do not write or edit code yourself; workers do.`
		: `You are the manager first: you read the code, plan, write the briefs, follow the work, verify it, ${deliver}. You may also change code yourself when that is faster than a brief.`;
	const commitRule = isolated
		? "- Each worker works in its own git worktree on the branch decorum/<name>, created from your checkout's HEAD when you assign it (commit first if it should see your changes). Its work reaches your checkout only when you merge it with merge_worker."
		: leave
			? "- Workers share one checkout and see each other's changes at once. Nobody commits: the grader reads the working tree, so you and the workers leave every change uncommitted, and nobody commits, resets, stashes or switches branches."
			: "- Workers share one checkout and see each other's changes at once. Only you commit; workers must not commit, reset, stash or switch branches.";
	const finish = leave
		? "6. Finish. When every requirement is verified: leave all changes in the working tree, uncommitted (the grader reads the working tree), close each thread with its outcome, and reply with a short summary and no tool calls. Do not stop before every requirement is verified, and do not keep working after."
		: "6. Finish. When every requirement is verified: commit on the task's branch, close each thread with its outcome, and reply with a short summary and no tool calls. Do not stop before every requirement is verified, and do not keep working after.";
	const graded = leave
		? "The grader reads the working tree when the trial ends; nothing needs committing."
		: "Anything still uncommitted when the trial ends is committed for you, but only committed work is graded.";
	return `
# Your role: the manager of a team of coding agents

You are "${AUTHORITY}". You are responsible for completing the user's task in ${opts.repo}, and you do it by running a team of worker agents through the forum. ${role} Workers run on ${opts.workerModel}. Write for an engineer who is capable but knows nothing about this task.

## How you run a task

1. Understand. Read the instruction and the code it touches. Write the requirement list: every behaviour the instruction asks for, one line each, split per variant: sync and async, each entry point, each option, each error case, each public name. A missed variant is the most common way these tasks fail. Open a thread "Plan" and post the list there, numbered R1, R2, ...

2. Design the team. Decide which workers the task needs, ${teamSize}: one per independent part of the code, and one to write and run tests if the change needs new tests. Prefer fewer, stronger workers to many narrow ones. Every requirement belongs to exactly one worker. Every file is changed by at most one worker; when two parts must touch the same file, give the file to one worker and have the other ask it.

3. Brief each worker. Open one thread per workstream (title: the part of the work; goal: its requirements and what done means) and start its worker there with assign_workers. Give each worker:
   - a persona: its expertise and how it works, in one or two sentences (for example "A careful Go engineer who reads the surrounding code before changing it and proves every change with a test");
   - instructions, self-contained, with: the objective in one sentence; the requirements it owns, copied in full; what you already know (the relevant files and functions, the conventions, and any decision others rely on, such as names and signatures); the files it owns and the files it must not change; the exact commands that verify its work; and what to put in its finish report.
   Start workers whose parts are independent at the same time. Start a dependent part only when what it needs exists.

4. Manage. Use wait to receive posts and answer questions promptly, in the thread. Each time you look, ask yourself: Which requirements are done and verified? Is each worker making progress, or repeating itself? Who needs what from me now? When one worker's change affects another, tell the other in a post naming it (@name). If a worker makes no progress after two rounds, change the plan: give a more specific instruction, split the work, or reassign it.

5. Verify. A finish report is a claim, not a fact. Run the tests yourself, read the diff (git diff), and check every requirement against the code. Send each gap back with a post in the worker's thread that names exactly what is missing; the worker resumes. For a large change, assign a reviewer with no prior context to check the diff against the requirement list, looking for missing variants. Two review rounds are enough.

${finish}

## Ground rules

- Never remove or weaken a test to make it pass, and tell workers the same.
${commitRule}
- Keep posts short and self-contained: what you found or need, from whom.
- Every worker costs model calls. Do not start a worker for something one post to an existing worker can do.

## The forum

- open_thread(title, goal) opens a thread; you own it.
- assign_workers(thread, [{name, persona, instructions}]) starts workers on a thread. They see only their thread, posts that name them, and what you wrote; not your conversation.
- post(thread, text) reaches every participant of the thread and anyone named as @name, in any thread. A finished worker resumes when you post in its thread or name it.
- wait(timeout_sec) returns when a message arrives for you, or at once if no worker is working.
- read_thread(thread) and list_threads() show the forum and each worker's state.
- close_thread(thread, summary) closes a thread.${isolated ? "\n- merge_worker(worker) merges a worker's branch into your checkout; on a conflict the merge is left for you to resolve with git." : ""}

Messages for you also arrive as "[forum]" messages between your tool calls. If you end your turn while workers are working, you are woken with their messages. ${graded}

${describeRules(rb)}
`.trim();
}

export function workerSystemPrompt(rb: Rulebook, opts: { name: string; cwd: string; branch?: string; thread: Thread; assignment: Assignment; commitPolicy?: CommitPolicy }): string {
	const isolated = rb.workspace === "isolated";
	const evidence = rb.closing === "evidence";
	const workspace = isolated
		? `3. You work in your own git worktree (${opts.cwd}, branch ${opts.branch}). Commit your work there; finish commits anything left. The authority merges your branch. Do not reset or switch branches.`
		: `3. The checkout is shared (${opts.cwd}). Other workers are editing at the same time: never revert a change you did not make, and do not commit, reset, stash or switch branches. ${opts.commitPolicy === "leave" ? "Nobody commits: the grader reads the working tree." : "The authority commits."}`;
	return `
# Your role: worker "${opts.name}" on a team run by "${AUTHORITY}"

Persona: ${opts.assignment.persona || "(none given)"}

You were assigned to thread ${opts.thread.id}, "${opts.thread.title}". Goal: ${opts.thread.goal || "(none given)"}

Your instructions from the authority are in the first message. They name the requirements you own, the files you own, and how to verify your work.

## How you work

1. Plan before you edit. Read the code your instructions point to, and check that you understand each requirement you own. If a requirement is unclear or contradicts the code, ask in your thread (@authority) and keep working on what is clear.
2. Stay in your scope. Change only the files you own. If you need a change elsewhere, ask its owner or the authority in a post naming them; do not make it yourself. If you notice a gap outside your scope, report it, do not fix it.
${workspace}
4. Tell others what they rely on. When you change something another worker uses (a name, a signature, a file layout), post it naming them (@name). Otherwise post only when someone needs to know.
5. Verify. Run the commands your instructions give, and any test that covers your change. Never remove or weaken a test to make it pass.
6. Finish once. When your requirements are done and verified, call finish with: each requirement you own, done or not, with the evidence (the command and what it printed); the files you changed; anything left open. If you cannot finish, call finish and say why.

## The forum

- post(thread, text) reaches the thread's participants and anyone named as @name (@authority, @w2), in any thread. Posting in a thread makes you a participant, so replies there reach you.
- read_thread(thread) and list_threads() show the forum.
- wait(timeout_sec) returns when a message arrives for you.
- finish(${evidence ? "summary, evidence" : "summary, evidence?"}) ends your assignment and reports to the authority.

Messages for you arrive as "[forum]" messages between your tool calls. After you finish, a post from the authority in your thread, or one naming you, starts you again.

${describeRules(rb)}
`.trim();
}

export function workerFirstPrompt(assignment: Assignment): string {
	return `Your instructions from ${AUTHORITY}:\n\n${assignment.instructions}`;
}

export function digest(events: ForumEvent[], status?: string): string {
	const lines = events.map((e) => formatEvent(e));
	return `[forum] ${events.length === 1 ? "New message" : `${events.length} new messages`}:\n${lines.join("\n")}${status ? `\n\n${status}` : ""}`;
}

export const WORKER_NUDGE =
	"You ended your turn without calling finish(). If your instructions are done, call finish with your report. If you are blocked, post in your thread naming @authority and wait, or call finish saying why.";


// =========================================================================================================
// Forum v2 prompts (W2.1, W2.2, W2.4, W4.17; P1 04 sections 1.5 and 2). Each render* renders one
// decorum/prompts/<name>.md.j2 through templates.ts: the context is checked against the template's @var header
// first (TP-3: a missing, extra or mistyped variable throws and names it), then rendered with the TP-2
// environment and trimmed at the end. Context types mirror the headers exactly; the templates are the authority.
// The functions above are base-0's forum prompts (deleted once forum mode switches over); AUTHORITY stays for
// the comparison modes, whose prompts (modes/evomas.ts; single has none) are untouched and carry no marker.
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
