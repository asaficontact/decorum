// Kernel options: settings the rulebook carries that are not rules (03-rules-and-rulebook.md, "Kernel options").
// Until W4.4 declares them (value, default, describe), the kernel reads today's legacy keys through these accessors.

import type { ValueSpec } from "./api.ts";
import type { Rulebook } from "./rulebook.ts";

/** The kernel options' value specs, for `rulebook check` (R-17: a key that is neither a rule nor an option is refused). */
export const KERNEL_OPTION_SPECS: { readonly [key: string]: ValueSpec } = {
	workspace: { kind: "enum", values: ["shared", "isolated"] },
};

/** `workspace`: shared (every agent works in the checkout) or isolated (a worktree and branch per worker). */
export function workspaceOption(rb: Rulebook): Rulebook["workspace"] {
	return rb.workspace;
}

/** The live-worker cap as the comparison modes read it (W1.8): they run at most this many coding agents at once and raise no hooks. */
export function maxLiveWorkers(rb: Rulebook): number {
	return rb.budget.max_live_workers;
}
