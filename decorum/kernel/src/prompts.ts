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
// Forum v2 prompts (M4 S0 stubs; stream E implements W2.1/W2.2/W2.4/W4.17). Each render* renders one
// decorum/prompts/<name>.md.j2 with one Nunjucks environment per trial (TP-2), checking the context against the
// template's @var header (TP-3) and trimming the end. Context types mirror the headers exactly; the templates are
// the authority. The functions above are today's (base-0) prompts and the comparison modes' (single).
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

/** reference_guide.md.j2. Built from the version's rules and kernel options only, never from --rule-mode (K-7a). */
export interface ReferenceGuideContext {
	readonly rulebook_name: string;
	readonly forum_rules: readonly GuideRuleLine[];
	readonly thread_types: readonly { readonly name: string; readonly description: string; readonly rules: readonly GuideRuleLine[] }[];
	readonly tools: readonly { readonly name: string; readonly args: string; readonly who: "all" | "manager" | "member"; readonly line: string }[];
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

/** The manager's system prompt (appended to pi's), ending with the TP-10 marker (constants.ts agentMarker). */
export function renderManager(_ctx: ManagerPromptContext): string {
	throw new Error("not implemented (stream E)");
}
/** A member's system prompt, ending with the TP-10 marker. */
export function renderMember(_ctx: MemberPromptContext): string {
	throw new Error("not implemented (stream E)");
}
/** The reference guide (passed as text into the manager and member prompts). */
export function renderReferenceGuide(_ctx: ReferenceGuideContext): string {
	throw new Error("not implemented (stream E)");
}
/** A member's prompt when one of its tasks starts. */
export function renderBrief(_ctx: BriefContext): string {
	throw new Error("not implemented (stream E)");
}
/** Messages delivered to an agent. */
export function renderDigest(_ctx: DigestContext): string {
	throw new Error("not implemented (stream E)");
}
/** The kernel's re-prompt to an idle member (H-10). */
export function renderNudge(_ctx: NudgeContext): string {
	throw new Error("not implemented (stream E)");
}
/** A refused action's tool error, `Refused by the rulebook (<rule key>): <reason>` (T-2). */
export function renderRefusal(_ctx: RefusalContext): string {
	throw new Error("not implemented (stream E)");
}
/** The re-prompt to the manager when `trial.end` is refused (H-2). */
export function renderManagerSentBack(_ctx: ManagerSentBackContext): string {
	throw new Error("not implemented (stream E)");
}
