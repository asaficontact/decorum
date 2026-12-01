// Kernel options (03-rules-and-rulebook.md section 7, W4.4): settings the rulebook carries that are not rules.
// Behaviour implemented in the kernel, value chosen in the rulebook. Each is declared with the same `value`,
// `default` and `describe` fields as a rule, so the registry (completeness, value checks, `rulebook complete`) and
// the reference guide treat rules and options uniformly. registry.ts cannot import this module (the rule machinery
// imports only itself and constants.ts): callers pass `KERNEL_CONFIG` into loadForumVersion / completeRulebook.
//
// Also here: the kernel's cross-key checks (R-22), typed accessors for the option values, and the comparison-mode
// accessor: single, vote and peer review keep today's budget and limits behaviour through the legacy `Rulebook`
// shape (`rt.rulebook`) built from the version's resolved rulebook (`comparisonRulebook`, `maxLiveWorkers`).

import type { Describe, RuleValue, RulebookView, Scope, ValueSpec } from "./api.ts";

/** A kernel option's declaration (structurally registry.ts `KernelOptionDecl`). */
export interface KernelOption {
	readonly key: string;
	readonly scope: readonly Scope[];
	readonly value: ValueSpec;
	readonly default: RuleValue;
	readonly describe: Describe;
}

/**
 * The six kernel options of section 7, in rulebook order. Each satisfies prompts.ts `GuideOption` ({ key, describe }):
 * pass `options: KERNEL_OPTIONS` to buildReferenceGuideContext. The sentences are the reference guide's
 * (test/fixtures/templates/reference_guide.json).
 */
export const KERNEL_OPTIONS: readonly KernelOption[] = [
	{
		key: "workspace",
		scope: ["forum"],
		value: { kind: "enum", values: ["shared", "isolated"] },
		default: "shared",
		describe: {
			shared: "Workspace: every agent works in the one shared checkout of the task.",
			isolated: "Workspace: each member works in its own git worktree and branch; the manager merges them.",
		},
	},
	{
		key: "team.spawn",
		scope: ["forum"],
		value: { kind: "enum", values: ["on_assign", "upfront"] },
		default: "on_assign",
		describe: {
			on_assign: "Starting members: a member starts when its first task starts.",
			upfront: "Starting members: every member of the plan starts when the plan is accepted.",
		},
	},
	{
		key: "member.idle_turns",
		scope: ["forum"],
		value: { kind: "int", min: 1, max: null },
		default: 3,
		describe: (v) => `Idle turns: when a member ends ${String(v)} turns in a row with its task in progress, the kernel marks the task stalled, tells the manager and frees the member.`,
	},
	{
		key: "request.timeout_sec",
		scope: ["forum"],
		value: { kind: "int", min: 30, max: null },
		default: 600,
		describe: (v) => `Requests: a request the manager has not answered within ${String(v)} seconds expires.`,
	},
	{
		key: "auto_open",
		scope: ["thread_type"],
		value: { kind: "bool" },
		default: false,
		describe: {
			true: "Opening: the kernel opens one thread of this type at the start, owned by the manager.",
			false: "Opening: threads of this type are opened with open_thread or in the plan.",
		},
	},
	{
		key: "auto_join",
		scope: ["thread_type"],
		value: { kind: "bool" },
		default: false,
		describe: {
			true: "Members: every member joins the open threads of this type when it starts.",
			false: "Members: no one is added to threads of this type automatically.",
		},
	},
];

/** The option table as the registry takes it (kept under its M1 name for hooks.ts `checkVersion`). */
export const KERNEL_OPTION_SPECS: readonly KernelOption[] = KERNEL_OPTIONS;

const num = (v: RuleValue | undefined): number | null => (typeof v === "number" ? v : null);

/** R-22, the cross-key checks the kernel owns: `team.min <= team.max` when `team.max` is not null; `team.max_live >= 1`. */
export function crossKeyProblem(view: RulebookView): { readonly key: string; readonly problem: string } | null {
	const min = num(view.forum["team.min"]);
	const max = num(view.forum["team.max"]);
	if (min !== null && max !== null && min > max) return { key: "team.min", problem: `forum.team.min (${min}) is above forum.team.max (${max})` };
	const live = view.forum["team.max_live"];
	if (live !== undefined && !(typeof live === "number" && live >= 1)) return { key: "team.max_live", problem: `forum.team.max_live (${JSON.stringify(live)}) must be at least 1` };
	return null;
}

/** Spread into loadForumVersion / completeRulebook callers: `{ ...KERNEL_CONFIG, set, ruleModes, load }`. */
export const KERNEL_CONFIG = { options: KERNEL_OPTIONS, crossCheck: crossKeyProblem } as const;

// ---------------------------------------------------------------- accessors (a resolved, checked rulebook)

const forumValue = (view: RulebookView, key: string): RuleValue => {
	const v = view.forum[key];
	return v !== undefined ? v : KERNEL_OPTIONS.find((o) => o.key === key)!.default;
};
const isView = (rb: Rulebook | RulebookView): rb is RulebookView => "forum" in rb && "thread_types" in rb;

/** `workspace`: shared (every agent works in the checkout) or isolated (a worktree and branch per member). */
export function workspaceOption(rb: Rulebook | RulebookView): Workspace {
	return isView(rb) ? (forumValue(rb, "workspace") as Workspace) : rb.workspace;
}

/** `team.spawn`: `on_assign` or `upfront`. */
export function teamSpawn(view: RulebookView): "on_assign" | "upfront" {
	return forumValue(view, "team.spawn") as "on_assign" | "upfront";
}

/** `member.idle_turns` (H-10): consecutive idle turns before a member's task is stalled. */
export function memberIdleTurns(view: RulebookView): number {
	return forumValue(view, "member.idle_turns") as number;
}

/** `request.timeout_sec` (F-21): how long a deferred request waits for the manager. */
export function requestTimeoutSec(view: RulebookView): number {
	return forumValue(view, "request.timeout_sec") as number;
}

/** `auto_open` of a thread type (false for a type the rulebook does not have). */
export function autoOpen(view: RulebookView, type: string): boolean {
	return view.thread_types[type]?.auto_open === true;
}

/** `auto_join` of a thread type (false for a type the rulebook does not have). */
export function autoJoin(view: RulebookView, type: string): boolean {
	return view.thread_types[type]?.auto_join === true;
}

/** The thread type the kernel opens at `trial.start` (R-21: at most one), or null. */
export function autoOpenedType(view: RulebookView): string | null {
	return Object.keys(view.thread_types).find((t) => view.thread_types[t]!.auto_open === true) ?? null;
}

// ---------------------------------------------------------------- the comparison modes (W4.19, K-6)

export type Visibility = "all" | "participants";
export type Posting = "all" | "participants";
export type Workspace = "shared" | "isolated";
export type Closing = "self" | "evidence";
export type AuthorityRole = "manager" | "player";

export interface Budget {
	/** Dollars for the whole trial, all agents together. null = no cap. */
	usd_per_trial: number | null;
	/** Workers working at the same time. */
	max_live_workers: number;
	/** Workers started over the whole trial. null = no cap. */
	max_workers_total: number | null;
	/** Workers the authority must have started before it may end the trial (legacy forum mode). 0 = none required. */
	min_workers_total: number;
	/** Seconds from start to forced finish. null = no cap. */
	wall_clock_sec: number | null;
}

/**
 * The legacy rulebook shape (M1 to M3, schema 1): what the comparison modes read (`rt.rulebook`: the budget's
 * dollars, wall clock and live cap) and what their summary.json records under `rulebook`.
 */
export interface Rulebook {
	name: string;
	description: string;
	visibility: Visibility;
	posting: Posting;
	workspace: Workspace;
	closing: Closing;
	authority: AuthorityRole;
	budget: Budget;
	norms: string;
}

/** A rulebook value the comparison modes cannot use (exit 2). */
export class OptionError extends Error {}

/**
 * The comparison-mode accessor: a version's resolved rulebook (section 6.1 format, `--set` applied) as the legacy
 * `Rulebook` the comparison modes (and, until forum mode switches over, the old forum path) read. Key mapping of
 * 05-implementation-plan.md M4: `thread.read` -> visibility, `thread.post` -> posting, `task.close` -> closing
 * (`manager` reads as `self`), `manager.edits` -> authority, `team.max_live`/`team.max`/`team.min` -> the budget's
 * worker caps, `limits` -> the dollars and the wall clock. A key the rulebook lacks takes base-1's value.
 */
export function comparisonRulebook(view: RulebookView): Rulebook {
	const f = view.forum;
	const int = (key: string, min: number, nullable: boolean, fallback: number | null): number | null => {
		if (!Object.hasOwn(f, key)) return fallback;
		const v = f[key];
		if (v === null && nullable) return null;
		if (typeof v !== "number" || !Number.isSafeInteger(v) || v < min)
			throw new OptionError(`forum.${key}: ${JSON.stringify(v)} is not an integer >= ${min}${nullable ? " or null" : ""}`);
		return v;
	};
	const minTotal = int("team.min", 0, false, 3)!;
	const maxTotal = int("team.max", 0, true, 6);
	if (maxTotal !== null && minTotal > maxTotal) throw new OptionError(`forum.team.min (${minTotal}) is above forum.team.max (${maxTotal}) (R-22)`);
	return {
		name: view.name,
		description: view.description,
		visibility: f["thread.read"] === "participants" ? "participants" : "all",
		posting: f["thread.post"] === "participants" ? "participants" : "all",
		workspace: f.workspace === "isolated" ? "isolated" : "shared",
		closing: f["task.close"] === "evidence" ? "evidence" : "self",
		authority: f["manager.edits"] === true ? "player" : "manager",
		budget: {
			usd_per_trial: view.limits.usd_per_trial,
			max_live_workers: int("team.max_live", 1, false, 4)!,
			max_workers_total: maxTotal,
			min_workers_total: minTotal,
			wall_clock_sec: view.limits.wall_clock_sec,
		},
		norms: view.norms,
	};
}

/** The live-worker cap as the comparison modes read it (W1.8): they run at most this many coding agents at once and raise no hooks. */
export function maxLiveWorkers(rb: Rulebook): number {
	return rb.budget.max_live_workers;
}
