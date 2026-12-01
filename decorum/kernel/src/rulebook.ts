// The comparison modes' legacy rulebook (K-6, C-12). Single, vote and peer review load no rule; they read their
// budget and limits from the legacy `Rulebook` shape (options.ts `comparisonRulebook` builds it from a version's
// resolved rulebook). This file keeps base-0's values as the default when no rulebook is given (the pinned
// comparison-mode goldens recorded them) and the legacy view the comparison modes hand to the state builder.
// The base-0 rulebook format and its parser went with v000-base0 at M4 (W4.14): every version is read by
// registry.ts.

import type { RulebookView } from "./api.ts";
import type { Rulebook } from "./options.ts";

export type { AuthorityRole, Budget, Closing, Posting, Rulebook, Visibility, Workspace } from "./options.ts";

/** Base-0's rulebook in the legacy shape: the comparison modes' default (their pinned goldens recorded it). */
export const BASE_RULEBOOK: Rulebook = {
	name: "base-0",
	description: "The open forum with a manager: the authority runs the work through workers and does not edit files itself; anyone reads and posts anywhere, workers share the checkout, a worker closes its own assignment; beyond that only the trial's limits are enforced.",
	visibility: "all",
	posting: "all",
	workspace: "shared",
	closing: "self",
	authority: "manager",
	budget: { usd_per_trial: 10, max_live_workers: 4, max_workers_total: 6, min_workers_total: 3, wall_clock_sec: 9000 },
	norms: "",
};

/**
 * The legacy rulebook as the state builder reads it (S-10, K-12) in the comparison modes: top-level keys are forum
 * keys, `budget.<key>` for the budget's other keys, no thread types. The limits are taken as the rulebook holds
 * them, so a runtime's effective wall clock reaches `state.limits` and `state.rulebook.limits`.
 */
export function legacyRulebookView(rb: Rulebook): RulebookView {
	const { usd_per_trial, wall_clock_sec, ...budget } = rb.budget;
	const forum: { [k: string]: string | number | null } = {
		visibility: rb.visibility,
		posting: rb.posting,
		workspace: rb.workspace,
		closing: rb.closing,
		authority: rb.authority,
	};
	for (const [k, v] of Object.entries(budget)) forum[`budget.${k}`] = v;
	return { name: rb.name, description: rb.description, limits: { usd_per_trial, wall_clock_sec }, forum, thread_types: {}, norms: rb.norms };
}
