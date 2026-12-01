// The reference guide of a forum trial (TP-5), built once per trial with prompts.ts `referenceGuide` (stream E) from
// the loaded version, the kernel options and the enforced limits. It never depends on the rule mode (K-7a).
//
// The kernel options' describe sentences belong to options.ts (stream A, W4.4). Until options.ts exports them as
// `KERNEL_OPTIONS` (GuideOption[]), the fallback sentences below are used.

import type { RuleValue } from "../api.ts";
import * as optionsModule from "../options.ts";
import type { GuideOption, GuideSource } from "../prompts.ts";
import { referenceGuide, SHELL_EDIT_DETECTION_SENTENCE } from "../prompts.ts";
import { SHELL_EDIT_DETECTION } from "../agents.ts";
import type { ForumRuntime } from "../trial.ts";

/** Kernel options (03 section 7) with a describe sentence per value; the fallback until options.ts declares them. */
export const FALLBACK_KERNEL_OPTIONS: readonly GuideOption[] = [
	{
		key: "workspace",
		describe: {
			shared: "Every agent works in the one shared checkout.",
			isolated: "Each member works in its own git worktree on the branch decorum/<name>; the manager merges it with merge_member.",
		},
	},
	{ key: "team.spawn", describe: { on_assign: "A member's session starts when its first task starts.", upfront: "Every team member's session starts when the plan is accepted." } },
	{ key: "member.idle_turns", describe: (v: RuleValue) => `A member whose turn ends ${String(v)} times in a row with its task still in progress has that task marked stalled and is freed.` },
	{ key: "request.timeout_sec", describe: (v: RuleValue) => `A request the manager has not answered within ${String(v)} seconds expires.` },
	{ key: "auto_open", describe: { true: "One thread of this type is opened at the start, owned by the manager.", false: "Threads of this type are opened only when asked for." } },
	{ key: "auto_join", describe: { true: "Every member joins every open thread of this type when it starts.", false: "Members join threads of this type when assigned to its tasks or by joining." } },
];

/** The kernel options the guide describes: options.ts's when it declares them, else the fallback. */
export function guideOptions(): readonly GuideOption[] {
	const declared = (optionsModule as unknown as { KERNEL_OPTIONS?: readonly GuideOption[] }).KERNEL_OPTIONS;
	return Array.isArray(declared) && declared.length ? declared : FALLBACK_KERNEL_OPTIONS;
}

/** The trial's reference guide, rendered. */
export function buildReferenceGuide(rt: ForumRuntime): string {
	const v = rt.registry!;
	const src: GuideSource = { rulebook: v.rulebook, registry: v.registry as unknown as GuideSource["registry"], options: guideOptions(), limits: rt.rulebookView.limits, limitsOfEnforcement: SHELL_EDIT_DETECTION ? [SHELL_EDIT_DETECTION_SENTENCE] : [] };
	return referenceGuide(src);
}
