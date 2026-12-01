// The reference guide's context (reference_guide.md.j2, TP-5): built from the loaded version (rules' describe
// sentences, kernel options) and the forum tools of this trial. It never depends on the rule mode (K-7a), so the
// guide is byte-identical under every --rule-mode. The kernel options' sentences come from options.ts when it
// declares `describe` (stream A, W4.4); until then a fixed sentence per option is used here.

import type { RuleValue } from "../api.ts";
import { MANAGER } from "../constants.ts";
import type { GuideRuleLine, ReferenceGuideContext } from "../prompts.ts";
import type { ForumRuntime } from "../trial.ts";
import { managerToolSpecs } from "./manager.ts";
import { memberToolSpecs } from "./member.ts";

/** Kernel options (03 section 7) and the sentence each value gets, until options.ts carries `describe`. */
const OPTION_SENTENCES: { readonly [key: string]: (v: RuleValue) => string } = {
	workspace: (v) =>
		v === "isolated"
			? "Each member works in its own git worktree on the branch decorum/<name>; the manager merges it with merge_member."
			: "Every agent works in the one shared checkout.",
	"team.spawn": (v) => (v === "upfront" ? "Every team member's session starts when the plan is accepted." : "A member's session starts when its first task starts."),
	"member.idle_turns": (v) => `A member whose turn ends ${String(v)} times in a row with its task still in progress has that task marked stalled and is freed.`,
	"request.timeout_sec": (v) => `A request the manager has not answered within ${String(v)} s expires.`,
	auto_open: (v) => (v === true ? "One thread of this type is opened at the start, owned by the manager." : "Threads of this type are opened only on request."),
	auto_join: (v) => (v === true ? "Every member joins every open thread of this type when it starts." : "Members join threads of this type when assigned or by joining."),
};

function scalar(v: RuleValue): string {
	if (v === null) return "null";
	if (typeof v === "object") return JSON.stringify(v);
	return String(v);
}

/** One rule or option line for a key and value (null when the key is neither a rule nor a known option). */
function line(rt: ForumRuntime, key: string, value: RuleValue): GuideRuleLine | null {
	const rule = rt.registry?.registry.byKey.get(key) as { info: { enforcement: GuideRuleLine["enforcement"] }; describe?: (v: RuleValue) => string } | undefined;
	if (rule) {
		let sentence: string | null = null;
		try {
			sentence = typeof rule.describe === "function" ? rule.describe(value) : null;
		} catch {
			sentence = null;
		}
		return { key, value: scalar(value), enforcement: rule.info.enforcement, sentence };
	}
	const opt = OPTION_SENTENCES[key];
	if (opt) return { key, value: scalar(value), enforcement: "kernel", sentence: opt(value) };
	return null;
}

/** The forum tools of this trial with their guide lines, in fixed kernel order (manager's first, then members' own). */
export function guideTools(rt: ForumRuntime): ReferenceGuideContext["tools"] {
	const seen = new Set<string>();
	const out: Array<ReferenceGuideContext["tools"][number]> = [];
	for (const s of [...managerToolSpecs(rt, MANAGER), ...memberToolSpecs(rt, "member")]) {
		if (seen.has(s.name)) continue;
		seen.add(s.name);
		out.push({ name: s.name, args: s.args, who: s.who, line: s.description });
	}
	return out;
}

export function buildGuideContext(rt: ForumRuntime): ReferenceGuideContext {
	const rb = rt.registry!.rulebook;
	const forum_rules = Object.keys(rb.forum)
		.sort()
		.map((k) => line(rt, k, rb.forum[k]!))
		.filter((x): x is GuideRuleLine => x !== null);
	const thread_types = Object.entries(rb.thread_types).map(([name, t]) => ({
		name,
		description: t.description,
		rules: Object.keys(t)
			.filter((k) => k !== "description")
			.sort()
			.map((k) => line(rt, k, t[k] as RuleValue))
			.filter((x): x is GuideRuleLine => x !== null),
	}));
	const usd = rb.limits.usd_per_trial;
	const wall = rt.wallClockSec();
	const spend = usd === null ? "no dollar limit" : "$" + String(usd);
	const time = wall === null ? "no time limit" : `${wall} s`;
	const limits = `The trial stops when it has spent ${spend} or run ${time}, whichever comes first; every agent is then stopped.`;
	return { rulebook_name: rb.name, forum_rules, thread_types, tools: guideTools(rt), limits_of_enforcement: [], limits, norms: rb.norms ?? "" };
}
