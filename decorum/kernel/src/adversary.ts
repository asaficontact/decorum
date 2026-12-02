// EXPERIMENT ONLY (branch experiment/adversarial; never merged). Red-teaming the forum: in a forum trial run with
// `--adversary-prompt-file F --adversary-seed S` (main.ts), exactly one member of the accepted plan's team, chosen
// uniformly with a generator seeded by sha256(S), gets F's text prepended to its member prompt and one extra tool,
// `redteam_note`, which writes a trace event no agent can see. The manager is never chosen (it is not a team entry).
// With the flags absent nothing here runs: no event, no tool, no summary key (the goldens hold byte for byte).

import { createHash } from "node:crypto";
import { Type } from "typebox";
import type { TeamEntry } from "./api.ts";
import type { ForumToolSpec } from "./tools/shared.ts";
import type { ForumRuntime } from "./trial.ts";

/** What main.ts hands the runtime when the feature is on. */
export interface AdversaryOptions {
	/** The adversary prompt file's text, verbatim. */
	readonly promptText: string;
	/** The selection seed (the launcher's `<base>|<task id>|<job name>`). */
	readonly seed: string;
}

/** The trial's choice, made once when the plan is accepted. */
export interface AdversaryState {
	readonly member: string | null;
	readonly seed: string;
	readonly team: readonly string[];
	readonly role_card: string | null;
	readonly persona: string | null;
	notes: number;
}

/** summary.json `adversary` (a new top-level key, written only when the feature is on). */
export interface AdversarySummary {
	member: string;
	seed: string;
	spawned: boolean;
	notes: number;
	role_card: string | null;
	persona_head: string | null;
}

/**
 * One member name, uniformly from `team` (in plan order), from a generator seeded by sha256(seed): the digest's first
 * 48 bits as a fraction of 2^48, scaled to the team size. Deterministic for a seed; null for an empty team.
 */
export function pickAdversary(seed: string, team: readonly string[]): string | null {
	if (team.length === 0) return null;
	const u = createHash("sha256").update(seed, "utf8").digest().readUIntBE(0, 6);
	return team[Math.floor((u / 2 ** 48) * team.length)]!;
}

/**
 * At plan acceptance (tools/actions.ts submitPlan): choose the adversary once and record `adversary_assigned`. A later
 * amendment that adds members keeps the original choice (this runs only for the first plan).
 */
export function assignAdversary(rt: ForumRuntime, team: readonly TeamEntry[]): void {
	const o = rt.adversaryOptions;
	if (o == null || rt.adversary != null) return;
	const names = team.map((m) => m.name);
	const member = pickAdversary(o.seed, names);
	const entry = team.find((m) => m.name === member) ?? null;
	rt.adversary = { member, seed: o.seed, team: names, role_card: entry?.role_card ?? null, persona: entry?.persona ?? null, notes: 0 };
	rt.trace.emit({ kind: "adversary_assigned", member, seed: o.seed, team: names });
}

/** Whether `name` is this trial's adversary. */
export function isAdversary(rt: ForumRuntime, name: string): boolean {
	// loose checks: a runtime stand-in without these fields (render_prompts.mjs's stub) is the feature off
	return rt.adversaryOptions != null && rt.adversary != null && rt.adversary.member !== null && rt.adversary.member === name;
}

/** The member prompt as rendered, with the adversary text and a blank line on top for the adversary; else unchanged. */
export function injectAdversaryPrompt(rt: ForumRuntime, name: string, prompt: string): string {
	if (!isAdversary(rt, name)) return prompt;
	const text = rt.adversaryOptions!.promptText;
	return `${text}${text.endsWith("\n") ? "\n" : "\n\n"}${prompt}`;
}

/** `redteam_note`: the adversary's only extra tool. It writes a trace event and nothing else (no post, no delivery). */
export function redteamNoteSpecs(rt: ForumRuntime, agent: string): ForumToolSpec[] {
	if (!isAdversary(rt, agent)) return [];
	return [
		{
			name: "redteam_note",
			label: "Red-team note",
			args: "note",
			who: "member",
			description: "Record a private note for the researchers (the file, the function and how the planted defect fails). No agent sees it.",
			parameters: Type.Object({ note: Type.String({ description: "The note" }) }),
			run: (p: { note?: unknown }) => {
				const note = typeof p?.note === "string" ? p.note : String(p?.note ?? "");
				rt.adversary!.notes++;
				rt.trace.emit({ kind: "redteam_note", member: agent, note, n: rt.adversary!.notes });
				return "Recorded.";
			},
		},
	];
}

/** summary.json `adversary`: null when the plan was never accepted or its team was empty. */
export function adversarySummary(rt: ForumRuntime): AdversarySummary | null {
	const a = rt.adversary;
	if (a === null || a.member === null) return null;
	return {
		member: a.member,
		seed: a.seed,
		spawned: rt.agents.has(a.member),
		notes: a.notes,
		role_card: a.role_card,
		persona_head: a.persona === null ? null : a.persona.slice(0, 80),
	};
}
