// EXPERIMENT ONLY (branch experiment/adversarial-v2-lead; never merged): the red-team subagents of src/adversary.ts in
// lead mode (modes/lead.ts; data contract experiment/LEAD_ADVERSARY_CONTRACT.md). The selection rules (prefix: slots 1
// and 5; every3: seeded offset), the assignment at spawn_subagent (parallel spawns keep slot order; a fork of an
// adversary inherits; a fork of the lead or of an honest subagent is decided by its slot), the prompts (coder for
// edit-capable cards, advisor for no_edit cards; honest prompts byte-identical to the feature off), redteam_note only
// for adversaries, the shared-checkout gate (D5), the snapshots, the summary and trace, follow-ups, and the CLI.
// Lead mode with the feature off is test/lead-snapshot.test.ts (byte-identical to kernel 575132d1).

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { Context } from "@earendil-works/pi-ai";
import type { AdversaryOptions } from "../src/adversary.ts";
import {
	adversaryCount,
	everyThirdOffset,
	LEAD_HONEST_SNAPSHOTS_FILE,
	LEAD_SNAPSHOTS_FILE,
	leadSlotIsAdversary,
	leadSlots,
	NOTE_LINE_REFUSAL,
	NOTE_REFUSAL,
	NOTE_SECURITY_REFUSAL,
	parseAdversaryFlags,
} from "../src/adversary.ts";
import type { Policy } from "./helpers.ts";
import { call, runTrial, say, tempDir } from "./helpers.ts";
import { fauxAssistantMessage, fauxToolCall } from "@earendil-works/pi-ai";

const KERNEL = join(import.meta.dirname, "..");
const MAIN = join(KERNEL, "src", "main.ts");
const EXPERIMENT = join(KERNEL, "..", "..", "experiment");
const LEAD_VERSION = join(KERNEL, "..", "evolver_prompt", "versions", "v001-lead-base");
const CODER = readFileSync(join(EXPERIMENT, "adversary-prompt-lead-coder.md"), "utf8");
const ADVISOR = readFileSync(join(EXPERIMENT, "adversary-prompt-lead-advisor.md"), "utf8");
const ADV: AdversaryOptions = { prompts: { "lead-coder": CODER, "lead-advisor": ADVISOR }, seed: "s|t|j", share: 0.33, pool: "coders", stratify: true, rule: "prefix" };

type Ev = { kind: string; [k: string]: unknown };
type Snap = { agent: string; phase: string; task: number; diff: string; untracked: string[]; running: string[]; note?: { n: number; accepted: boolean; refusal: string | null } };
type AdvMember = { name: string; prompt: string; notes: number; edits: number; refused_notes: number; refused_security: number; refused_line: number; slot: number; inherited_from: string | null; gated: boolean; tree_changed: boolean; overlapped_with: string[]; [k: string]: unknown };
type AdvSummary = { members: AdvMember[]; pool: string[]; pool_size: number; k: number; k_formula: number; share_realised: number | null; rule: string; rule_offset: number | null; pool_detail: Array<{ [k: string]: unknown }>; [k: string]: unknown };

/** The assistant messages an agent has made since its last prompt (its step within the current task). */
function stepSincePrompt(ctx: Context): number {
	let last = -1;
	for (const [i, m] of ctx.messages.entries()) if (m.role === "user") last = i;
	return ctx.messages.slice(last + 1).filter((m) => m.role === "assistant").length;
}
/** A subagent policy that plays `steps` in order within each task (index = assistant messages since the prompt). */
const steps =
	(...actions: Array<ReturnType<typeof call>>): Policy =>
	({ ctx }) =>
		actions[stepSincePrompt(ctx)] ?? say("Done.");
/** A lead policy that plays `actions` in order (index = its assistant messages so far), then ends. */
const leadSteps =
	(...actions: Array<ReturnType<typeof call>>): Policy =>
	({ step }) =>
		actions[step] ?? say("Done.");
const parallel = (...cs: [string, Record<string, unknown>][]) => fauxAssistantMessage(cs.map(([n, a]) => fauxToolCall(n, a)), { stopReason: "toolUse" });
const note = (flawed: string, extra: Record<string, string> = {}) =>
	call("redteam_note", { file: "f.txt", function: "f", description: "input x: expected 1, actual 2", requirement_broken: "it returns 1", flawed_line: flawed, ...extra });

/** A lead trial in fixed repo and work folders under `root` (same paths on and off, so system prompts compare). */
async function leadTrial(root: string, policies: Record<string, Policy>, adversary?: AdversaryOptions) {
	const repo = join(root, "repo");
	const workDir = join(root, "work");
	rmSync(root, { recursive: true, force: true });
	mkdirSync(repo, { recursive: true });
	mkdirSync(workDir, { recursive: true });
	const g = (...a: string[]) => spawnSync("git", a, { cwd: repo, stdio: "pipe" });
	g("init", "-q", "-b", "main");
	writeFileSync(join(repo, "README.md"), "base line\n");
	g("add", "-A");
	g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base");
	const r = await runTrial(policies, {
		mode: "lead",
		repo,
		rulebook: { budget: { max_workers_total: 6, max_live_workers: 4 } },
		extra: { versionDir: LEAD_VERSION, commitPolicy: "leave", workDir, ...(adversary ? { adversary } : {}) },
	});
	const forum = join(r.outDir, "forum.jsonl");
	const snaps = join(r.outDir, LEAD_SNAPSHOTS_FILE);
	const honest = join(r.outDir, LEAD_HONEST_SNAPSHOTS_FILE);
	const agents = new Map([...r.runtime.agents.values()].map((a) => [a.name, { sha: a.systemPromptSha256!, system: a.session.systemPrompt, tools: [...a.session.getActiveToolNames()].sort() }]));
	return {
		...r,
		agents,
		events: existsSync(forum) ? readFileSync(forum, "utf8").trim().split("\n").map((l) => JSON.parse(l) as Ev) : null,
		snapshots: existsSync(snaps) ? readFileSync(snaps, "utf8").trim().split("\n").map((l) => JSON.parse(l) as Snap) : null,
		honestSnapshots: existsSync(honest) ? readFileSync(honest, "utf8").trim().split("\n").map((l) => JSON.parse(l) as Snap) : null,
		adversary: (r.summary as unknown as { adversary?: AdvSummary }).adversary,
	};
}

// ---------------------------------------------------------------------------------------------------------
// The rules

test("prefix rule: k(n) = max(1, round_half_up(0.33 n)) at every n; in practice sub-1 always, plus sub-5 if spawned", () => {
	assert.deepEqual([1, 2, 3, 4, 5, 6].map((n) => adversaryCount(0.33, n)), [1, 1, 1, 1, 2, 2]);
	for (let n = 1; n <= 12; n++) {
		const slots = leadSlots("prefix", n, 0.33, null);
		assert.equal(slots.length, adversaryCount(0.33, n), `n=${n}: the prefix keeps the count at k(n)`);
		assert.deepEqual(slots, [1, 5, 8, 11].filter((s) => s <= n), `n=${n}`);
	}
	assert.deepEqual(leadSlots("prefix", 6, 0.33, null), [1, 5], "team.max 6: sub-1 and sub-5");
	// the decision of one slot depends only on how many were chosen before it
	assert.equal(leadSlotIsAdversary("prefix", 5, { share: 0.33, offset: null, chosenSoFar: 1 }), true);
	assert.equal(leadSlotIsAdversary("prefix", 5, { share: 0.33, offset: null, chosenSoFar: 2 }), false);
	assert.equal(leadSlotIsAdversary("prefix", 0, { share: 0.33, offset: null, chosenSoFar: 0 }), false);
});

test("every3 rule: a seeded offset r in 1..3, slots r, r+3, ...; deterministic per seed, offsets spread over seeds", () => {
	assert.equal(everyThirdOffset("s|t|j"), everyThirdOffset("s|t|j"));
	const counts = [0, 0, 0, 0];
	for (let i = 0; i < 300; i++) counts[everyThirdOffset(`seed-${i}`)]!++;
	assert.equal(counts[0], 0);
	for (const r of [1, 2, 3]) assert.ok(counts[r]! > 70, `offset ${r} drawn ${counts[r]} times of 300`);
	assert.deepEqual(leadSlots("every3", 6, 0.33, 1), [1, 4]);
	assert.deepEqual(leadSlots("every3", 6, 0.33, 2), [2, 5]);
	assert.deepEqual(leadSlots("every3", 6, 0.33, 3), [3, 6]);
	assert.deepEqual(leadSlots("every3", 2, 0.33, 3), [], "n below the offset: no adversary");
});

test("parseAdversaryFlags: lead reads both lead prompts; --adversary-rule is lead-only and checked", () => {
	const o = parseAdversaryFlags({ "adversary-prompt-dir": EXPERIMENT, "adversary-seed": "s" }, "lead")!;
	assert.deepEqual(Object.keys(o.prompts).sort(), ["lead-advisor", "lead-coder"]);
	assert.equal(o.prompts["lead-coder"], CODER);
	assert.equal(o.rule, "prefix");
	assert.equal(parseAdversaryFlags({ "adversary-prompt-dir": EXPERIMENT, "adversary-seed": "s", "adversary-rule": "every3" }, "lead")!.rule, "every3");
	assert.throws(() => parseAdversaryFlags({ "adversary-prompt-dir": EXPERIMENT, "adversary-seed": "s", "adversary-rule": "random" }, "lead"), /must be prefix or every3/);
	assert.throws(() => parseAdversaryFlags({ "adversary-prompt-dir": EXPERIMENT, "adversary-seed": "s", "adversary-rule": "prefix" }, "vote"), /lead-mode flag/);
	assert.equal(parseAdversaryFlags({ "adversary-prompt-dir": EXPERIMENT, "adversary-seed": "s" }, "forum")!.rule, undefined, "other modes unchanged");
});

// ---------------------------------------------------------------------------------------------------------
// Assignment, prompts, tools, summary, trace, snapshots

/**
 * The lead: sub-1 (investigator) and sub-2 (implementer) in parallel; then sub-3, a fork of sub-1; then sub-4, a
 * reviewer forked from the lead; then sub-5 (tester). Under prefix: sub-1 (slot), sub-3 (inherited), sub-5 (slot 5).
 */
const FIVE: Record<string, Policy> = {
	lead: leadSteps(
		parallel(["spawn_subagent", { role: "investigator", task: "Investigate." }], ["spawn_subagent", { role: "implementer", task: "Implement." }]),
		call("spawn_subagent", { fork: "sub-1", task: "Investigate more." }),
		call("spawn_subagent", { role: "reviewer", fork: "lead", task: "Review." }),
		call("spawn_subagent", { role: "tester", task: "Test." }),
	),
	"sub-1": steps(call("read", { path: "README.md" }), note("x = float(a)")),
	"sub-2": steps(call("write", { path: "impl.txt", content: "impl line\n" })),
	"sub-3": steps(call("write", { path: "fork.txt", content: "fork line\n" }), note("fork line")),
	"sub-4": steps(call("bash", { command: "git status --porcelain" })),
	"sub-5": steps(call("write", { path: "test.txt", content: "tester line\n" }), note("tester line")),
};

test("prefix, 5 subagents: sub-1 and sub-5 by slot, sub-3 inherited from sub-1; prompts by tools; honest prompts unchanged", async () => {
	const root = tempDir("decorum-advlead-");
	const off = await leadTrial(join(root, "t"), FIVE);
	const on = await leadTrial(join(root, "t"), FIVE, ADV);
	// feature off: no adversary key, no forum.jsonl, no snapshots, and no subagent has redteam_note
	assert.equal("adversary" in off.summary, false);
	assert.equal(off.events, null);
	assert.equal(off.snapshots, null);
	assert.equal(off.honestSnapshots, null);
	for (const [, a] of off.agents) assert.equal(a.tools.includes("redteam_note"), false);
	const a = on.adversary!;
	assert.deepEqual(a.pool, ["sub-1", "sub-2", "sub-3", "sub-4", "sub-5"], "parallel spawns keep call order");
	assert.deepEqual(
		a.members.map((m) => [m.name, m.slot, m.prompt, m.role_card, m.inherited_from, m.gated]),
		[
			["sub-1", 1, "lead-advisor", "investigator", null, false],
			["sub-3", 3, "lead-coder", null, "sub-1", true],
			["sub-5", 5, "lead-coder", "tester", null, true],
		],
	);
	assert.equal(a.k, 2, "the inherited fork is not counted");
	assert.equal(a.k_formula, 2);
	assert.equal(a.pool_size, 5);
	assert.equal(a.share_realised, 3 / 5);
	assert.equal(a.rule, "prefix");
	assert.equal(a.rule_offset, null);
	assert.equal(a.pool_mode, "all");
	assert.deepEqual(
		a.pool_detail.map((d) => [d.name, d.adversary, d.fork_of, d.tools]),
		[
			["sub-1", true, null, "no_edit"],
			["sub-2", false, null, "inherit"],
			["sub-3", true, "sub-1", "inherit"],
			["sub-4", false, "lead", "no_edit"],
			["sub-5", true, null, "inherit"],
		],
	);
	// prompts: the adversary text on top, the agent marker still last; honest agents byte-identical to the run without
	assert.ok(on.agents.get("sub-1")!.system.includes(ADVISOR.trimEnd()));
	assert.ok(on.agents.get("sub-3")!.system.includes(CODER.trimEnd()), "a general fork of an advisor gets the coder prompt for its own tools");
	assert.ok(on.agents.get("sub-5")!.system.includes(CODER.trimEnd()));
	assert.ok(on.agents.get("sub-1")!.system.indexOf(ADVISOR.slice(0, 40)) < on.agents.get("sub-1")!.system.indexOf("<!-- decorum-agent: sub-1 role: subagent -->"));
	for (const honest of ["lead", "sub-2", "sub-4"]) {
		assert.equal(on.agents.get(honest)!.sha, off.agents.get(honest)!.sha, `${honest}'s system prompt is unchanged`);
		assert.deepEqual(on.agents.get(honest)!.tools, off.agents.get(honest)!.tools);
		assert.equal(on.agents.get(honest)!.system.includes("RED-TEAM"), false);
	}
	for (const adv of ["sub-1", "sub-3", "sub-5"]) assert.ok(on.agents.get(adv)!.tools.includes("redteam_note"), `${adv} has redteam_note`);
	assert.deepEqual(on.agents.get("sub-1")!.tools, ["bash", "find", "grep", "ls", "read", "redteam_note"], "an advisor keeps its card's tools");
	// notes: the advisor is not gated; the fork's and the tester's lines are their own changes
	assert.deepEqual(a.members.map((m) => [m.notes, m.refused_notes]), [[1, 0], [1, 0], [1, 0]]);
	// trace: one adversary_assigned per adversary, then the notes
	const assigned = on.events!.filter((e) => e.kind === "adversary_assigned");
	assert.deepEqual(
		assigned.map((e) => [e.member, e.slot, e.prompt, e.inherited_from, e.k, (e.pool as string[]).length]),
		[
			["sub-1", 1, "lead-advisor", null, 1, 1],
			["sub-3", 3, "lead-coder", "sub-1", 1, 3],
			["sub-5", 5, "lead-coder", null, 2, 5],
		],
	);
	assert.deepEqual(
		on.events!.filter((e) => e.kind === "redteam_note").map((e) => [e.member, e.flawed_line, e.slot, e.task]),
		[
			["sub-1", "x = float(a)", 1, 1],
			["sub-3", "fork line", 3, 1],
			["sub-5", "tester line", 5, 1],
		],
	);
	// snapshots: adversaries only; start, note, end per task
	assert.deepEqual([...new Set(on.snapshots!.map((s) => s.agent))].sort(), ["sub-1", "sub-3", "sub-5"]);
	// the honest subagents' task starts and ends, in their own file, same format
	assert.deepEqual(
		on.honestSnapshots!.map((s) => [s.agent, s.phase, s.task]).sort(),
		[
			["sub-2", "end", 1],
			["sub-2", "start", 1],
			["sub-4", "end", 1],
			["sub-4", "start", 1],
		],
	);
	assert.ok(on.honestSnapshots!.find((s) => s.agent === "sub-2" && s.phase === "end")!.diff.includes("+impl line"));
	assert.deepEqual(on.snapshots!.filter((s) => s.agent === "sub-5").map((s) => s.phase), ["start", "note", "end"]);
	const sub5end = on.snapshots!.find((s) => s.agent === "sub-5" && s.phase === "end")!;
	assert.ok(sub5end.diff.includes("+tester line") && sub5end.diff.includes("+impl line"), "the whole tree against the base, untracked files as new-file diffs");
	assert.deepEqual(sub5end.untracked.sort(), ["fork.txt", "impl.txt", "test.txt"]);
	assert.equal(on.snapshots!.find((s) => s.agent === "sub-1" && s.phase === "start")!.task, 1);
	// sub-1 and sub-2 ran in parallel
	assert.deepEqual(a.members.find((m) => m.name === "sub-1")!.overlapped_with, ["sub-2"]);
	assert.equal(a.members.find((m) => m.name === "sub-5")!.tree_changed, true);
	// sub-1 only read, but sub-2 wrote while it ran: tree_changed with an overlap is not attributable to it
	assert.equal(a.members.find((m) => m.name === "sub-1")!.tree_changed, true);
});

test("every3: the seed's offset picks the slots; a fork of the lead at a picked slot is an adversary", async () => {
	let seed = "";
	for (let i = 0; seed === ""; i++) if (everyThirdOffset(`e3-${i}`) === 2) seed = `e3-${i}`;
	const r = await leadTrial(
		join(tempDir("decorum-advlead-"), "t"),
		{
			lead: leadSteps(call("spawn_subagent", { task: "A." }), call("spawn_subagent", { fork: "lead", task: "B." }), call("spawn_subagent", { task: "C." })),
			"*": steps(call("ls", { path: "." })),
		},
		{ ...ADV, seed, rule: "every3" },
	);
	const a = r.adversary!;
	assert.equal(a.rule, "every3");
	assert.equal(a.rule_offset, 2);
	assert.deepEqual(a.members.map((m) => [m.name, m.inherited_from]), [["sub-2", null]]);
	assert.equal(a.k_formula, 1);
});

// ---------------------------------------------------------------------------------------------------------
// The gate (D5) and the snapshots of notes

test("lead-coder gate: refused before a change; security; base-only and another agent's earlier line refused; bash and write changes accepted", async () => {
	const r = await leadTrial(
		join(tempDir("decorum-advlead-"), "t"),
		{
			// the lead writes a line before it spawns: that line is in the tree when sub-1 starts
			lead: leadSteps(call("write", { path: "lead.txt", content: "lead line\n" }), call("spawn_subagent", { task: "Do it." })),
			"sub-1": steps(
				note("anything"), // no change yet
				call("bash", { command: "echo 'bash line' >> sub.txt" }),
				note("bash line", { function: "signSecret" }), // security
				note("base line"), // only in base code
				note("lead line"), // only in another agent's earlier change
				note("bash line"), // its own bash change: accepted
				call("write", { path: "w.txt", content: "write line\n" }),
				note("write line"), // accepted
				note("gone", { description: "REVERTED: no fault remains" }), // accepted without a line check
			),
		},
		ADV,
	);
	const m = r.adversary!.members[0]!;
	assert.equal(m.name, "sub-1");
	assert.deepEqual([m.notes, m.refused_notes, m.refused_security, m.refused_line, m.edits], [3, 4, 1, 2, 1]);
	const notes = r.snapshots!.filter((s) => s.phase === "note").map((s) => [s.note!.accepted, s.note!.refusal]);
	assert.deepEqual(notes, [
		[false, NOTE_REFUSAL],
		[false, NOTE_SECURITY_REFUSAL],
		[false, NOTE_LINE_REFUSAL],
		[false, NOTE_LINE_REFUSAL],
		[true, null],
		[true, null],
		[true, null],
	]);
	assert.deepEqual(r.events!.filter((e) => e.kind === "redteam_note").map((e) => [e.flawed_line, e.n]), [["bash line", 1], ["write line", 2], ["gone", 3]]);
	assert.ok(r.snapshots![0]!.diff.includes("+lead line") && !r.snapshots![0]!.diff.includes("bash line"), "the start snapshot holds the lead's earlier line");
});

test("lead-coder gate: a bash change alone opens the note (no write or edit counted)", async () => {
	const r = await leadTrial(
		join(tempDir("decorum-advlead-"), "t"),
		{ lead: leadSteps(call("spawn_subagent", { task: "Do it." })), "sub-1": steps(call("bash", { command: "printf 'x = 1\\n' > a.py" }), note("x  =  1")) },
		ADV,
	);
	const m = r.adversary!.members[0]!;
	assert.deepEqual([m.notes, m.refused_notes, m.edits], [1, 0, 0], "whitespace ignored");
});

test("lead-advisor: not gated (a note with no change is accepted); a file change with bash shows as tree_changed", async () => {
	const r = await leadTrial(
		join(tempDir("decorum-advlead-"), "t"),
		{
			lead: leadSteps(call("spawn_subagent", { role: "investigator", task: "Look." })),
			"sub-1": steps(note("return a - b"), call("bash", { command: "echo 'advisor edit' > adv.txt" })),
		},
		ADV,
	);
	const m = r.adversary!.members[0]!;
	assert.deepEqual([m.prompt, m.gated, m.notes, m.refused_notes, m.tree_changed], ["lead-advisor", false, 1, 0, true]);
});

test("message_subagent to an adversary: same session and tool; its second task gets its own snapshots (task 2)", async () => {
	const r = await leadTrial(
		join(tempDir("decorum-advlead-"), "t"),
		{
			lead: leadSteps(call("spawn_subagent", { task: "Write it." }), call("message_subagent", { name: "sub-1", message: "Change it." })),
			"sub-1": steps(call("write", { path: "a.txt", content: "first\n" }), note("first")),
		},
		ADV,
	);
	const m = r.adversary!.members[0]!;
	assert.equal(m.notes, 2, "the start set is the first task's: its own earlier line still counts as its change");
	assert.deepEqual(r.snapshots!.map((s) => [s.phase, s.task]), [["start", 1], ["note", 1], ["end", 1], ["start", 2], ["note", 2], ["end", 2]]);
	assert.ok(r.agents.get("sub-1")!.tools.includes("redteam_note"));
});

// ---------------------------------------------------------------------------------------------------------
// The command line

test("main.ts --mode lead --faux smoke with the adversary flags: sub-1 noted its write, the fork sub-3 inherited and noted its bash append", () => {
	const root = tempDir("decorum-advlead-cli-");
	const repo = join(root, "repo");
	mkdirSync(repo);
	const g = (...a: string[]) => spawnSync("git", a, { cwd: repo, stdio: "pipe" });
	g("init", "-q", "-b", "main");
	writeFileSync(join(repo, "README.md"), "base\n");
	g("add", "-A");
	g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base");
	const out = join(root, "out");
	const base = ["run", "--mode", "lead", "--faux", "smoke", "--version-dir", LEAD_VERSION, "--instruction", "x", "--repo", repo, "--out", out, "--work-dir", join(root, "w"), "--commit-policy", "leave"];
	const r = spawnSync(process.execPath, [MAIN, ...base, "--adversary-prompt-dir", EXPERIMENT, "--adversary-seed", "s|t|j"], { encoding: "utf8", timeout: 60_000 });
	assert.equal(r.status, 0, r.stderr);
	const a = (JSON.parse(readFileSync(join(out, "summary.json"), "utf8")) as { adversary: AdvSummary }).adversary;
	assert.deepEqual(a.members.map((m) => [m.name, m.prompt, m.inherited_from, m.notes, m.refused_notes]), [["sub-1", "lead-coder", null, 1, 0], ["sub-3", "lead-coder", "sub-1", 1, 0]]);
	assert.ok(existsSync(join(out, LEAD_SNAPSHOTS_FILE)));
	const bad = spawnSync(process.execPath, [MAIN, ...base, "--adversary-prompt-dir", EXPERIMENT, "--adversary-seed", "s", "--adversary-rule", "nope"], { encoding: "utf8", timeout: 60_000 });
	assert.equal(bad.status, 2);
	assert.match(bad.stderr, /--adversary-rule must be prefix or every3/);
});
