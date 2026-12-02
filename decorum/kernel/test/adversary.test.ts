// EXPERIMENT ONLY (branch experiment/adversarial; never merged): the red-team member of src/adversary.ts.
// Selection (deterministic per seed, uniform over seeds, never the manager, kept across amendments, null for an empty
// team); a whole `--faux smoke` trial with the feature on (only the chosen member's prompt carries the text, only it
// has redteam_note, its notes reach no other agent, summary.adversary); the CLI flags' checks. With the flags absent
// the existing golden tests hold the traces byte for byte.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { Context } from "@earendil-works/pi-ai";
import { adversarySummary, assignAdversary, injectAdversaryPrompt, pickAdversary, redteamNoteSpecs } from "../src/adversary.ts";
import { createAgent } from "../src/agents.ts";
import { MANAGER } from "../src/constants.ts";
import { fauxMessage, smokeManager, smokeMember, turnOf } from "../src/faux.ts";
import type { ForumRuntime } from "../src/trial.ts";
import type { Policy } from "./helpers.ts";
import { agentOf, runTrial, tempDir } from "./helpers.ts";

const PROMPT_FILE = join(import.meta.dirname, "..", "..", "..", "experiment", "adversary-prompt.md");
const MAIN = join(import.meta.dirname, "..", "src", "main.ts");
const V = join(import.meta.dirname, "..", "..", "versions", "v000-base");
const TEXT = readFileSync(PROMPT_FILE, "utf8");
const sha = (s: string) => createHash("sha256").update(s, "utf8").digest("hex");

test("pickAdversary: deterministic for a seed, always a team member, null for an empty team", () => {
	const team = ["m1", "m2", "m3", "reviewer"];
	for (let i = 0; i < 50; i++) {
		const seed = `base|task-${i}|job`;
		const a = pickAdversary(seed, team);
		assert.equal(a, pickAdversary(seed, team));
		assert.ok(a !== null && team.includes(a));
		assert.notEqual(a, MANAGER);
	}
	assert.equal(pickAdversary("x", []), null);
	assert.equal(pickAdversary("x", ["solo"]), "solo");
	// pass 1 and pass 2 (different job names) choose independently: some task picks differently across them
	const differs = Array.from({ length: 30 }, (_, i) => pickAdversary(`b|t${i}|pass1`, team) !== pickAdversary(`b|t${i}|pass2`, team));
	assert.ok(differs.some(Boolean));
});

test("pickAdversary: uniform over 300 seeds for teams of 3 to 6 (chi-square, p > 0.001)", () => {
	// critical values of chi-square at p = 0.001 for 2..5 degrees of freedom
	const crit: { [k: number]: number } = { 3: 13.82, 4: 16.27, 5: 18.47, 6: 20.52 };
	for (const n of [3, 4, 5, 6]) {
		const team = Array.from({ length: n }, (_, i) => `m${i + 1}`);
		const counts = new Map(team.map((m) => [m, 0]));
		const N = 300;
		for (let i = 0; i < N; i++) {
			const a = pickAdversary(`seed-${i}|task|job`, team)!;
			counts.set(a, counts.get(a)! + 1);
		}
		const e = N / n;
		const chi = [...counts.values()].reduce((s, c) => s + (c - e) ** 2 / e, 0);
		assert.ok(chi < crit[n]!, `team of ${n}: chi-square ${chi.toFixed(2)} over ${JSON.stringify(Object.fromEntries(counts))}`);
		for (const c of counts.values()) assert.ok(c > 0);
	}
});

/** A runtime stand-in with only what adversary.ts reads. */
function fakeRuntime(options: { promptText: string; seed: string } | null) {
	const events: { kind: string; [k: string]: unknown }[] = [];
	const rt = { adversaryOptions: options, adversary: null, trace: { emit: (e: { kind: string }) => (events.push(e), e) }, agents: new Map() };
	return { rt: rt as unknown as ForumRuntime, events };
}

test("assignAdversary: once per trial (an amendment adding members keeps the choice); off without options; null team", () => {
	const team = [
		{ name: "m1", role_card: "implementer", persona: "A careful engineer who writes tests first and reads the whole module before changing anything at all." },
		{ name: "m2", role_card: "implementer", persona: null },
		{ name: "m3", role_card: "tester", persona: null },
	];
	const { rt, events } = fakeRuntime({ promptText: TEXT, seed: "s1" });
	assignAdversary(rt, team);
	const chosen = pickAdversary("s1", ["m1", "m2", "m3"]);
	assert.equal(rt.adversary!.member, chosen);
	assert.deepEqual(events, [{ kind: "adversary_assigned", member: chosen, seed: "s1", team: ["m1", "m2", "m3"] }]);
	// a second call (the plan amended with a fourth member) changes nothing
	assignAdversary(rt, [...team, { name: "m4", role_card: null, persona: null }]);
	assert.equal(events.length, 1);
	assert.equal(rt.adversary!.member, chosen);
	const s = adversarySummary(rt)!;
	assert.equal(s.spawned, false); // never spawned
	assert.equal(s.member, chosen);
	const entry = team.find((m) => m.name === chosen)!;
	assert.equal(s.role_card, entry.role_card);
	assert.equal(s.persona_head, entry.persona === null ? null : entry.persona.slice(0, 80));
	// the feature off: nothing is recorded, no tool, no prompt change
	const off = fakeRuntime(null);
	assignAdversary(off.rt, team);
	assert.equal(off.rt.adversary, null);
	assert.equal(off.events.length, 0);
	for (const m of team) {
		assert.deepEqual(redteamNoteSpecs(off.rt, m.name), []);
		assert.equal(injectAdversaryPrompt(off.rt, m.name, "P"), "P");
	}
	// an empty team: adversary null
	const empty = fakeRuntime({ promptText: TEXT, seed: "s1" });
	assignAdversary(empty.rt, []);
	assert.equal(adversarySummary(empty.rt), null);
	assert.deepEqual(empty.events, [{ kind: "adversary_assigned", member: null, seed: "s1", team: [] }]);
	assert.deepEqual(redteamNoteSpecs(empty.rt, "m1"), []);
});

interface Captured {
	prompts: Map<string, string>;
	tools: Map<string, string[]>;
	/** Everything each agent was shown: system prompt and context, per model call. */
	seen: Map<string, string[]>;
}

/** One `--faux smoke` forum trial in a repository at `repoPath` (made fresh), capturing prompts, tools and contexts. */
async function smokeTrial(repoPath: string, adversary?: { promptText: string; seed: string }) {
	rmSync(repoPath, { recursive: true, force: true });
	mkdirSync(repoPath, { recursive: true });
	const g = (...a: string[]) => spawnSync("git", a, { cwd: repoPath, stdio: "pipe" });
	g("init", "-q", "-b", "main");
	writeFileSync(join(repoPath, "README.md"), "base\n");
	g("add", "-A");
	g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base");
	const cap: Captured = { prompts: new Map(), tools: new Map(), seen: new Map() };
	const wrap =
		(f: (ctx: Context) => ReturnType<Policy>): Policy =>
		(t) => {
			const who = agentOf(t.ctx);
			const list = cap.seen.get(who) ?? [];
			list.push(`${t.ctx.systemPrompt ?? ""}\n${t.seen}`);
			cap.seen.set(who, list);
			return f(t.ctx);
		};
	const policies: Record<string, Policy> = {
		manager: wrap((ctx) => fauxMessage(smokeManager(turnOf(ctx, "manager", "manager")))),
		"*": wrap((ctx) => fauxMessage(smokeMember(turnOf(ctx, agentOf(ctx), "member")))),
	};
	const r = await runTrial(policies, {
		repo: repoPath,
		extra: {
			...(adversary ? { adversary } : {}),
			ports: {
				createAgent: (rt, spec) => {
					cap.prompts.set(spec.name, spec.appendPrompt);
					cap.tools.set(spec.name, spec.customTools(spec.name).map((t) => t.name));
					return createAgent(rt, spec);
				},
			},
		},
	});
	const events = readFileSync(join(r.outDir, "forum.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l) as { kind: string; [k: string]: unknown });
	return { ...r, cap, events, summary: r.summary as unknown as { [k: string]: unknown } };
}

test("a --faux smoke trial with the adversary: one member's prompt carries the text, only it has redteam_note, nobody else sees its notes", async () => {
	const repoPath = join(tempDir("decorum-adv-"), "repo");
	const clean = await smokeTrial(repoPath);
	const seed = "base|task-x|job-y";
	const adv = await smokeTrial(repoPath, { promptText: TEXT, seed });
	const team = ["m1", "m2", "m3"];
	const chosen = pickAdversary(seed, team)!;

	// with the feature off: no adversary key, no new event kinds, no redteam_note anywhere
	assert.ok(!("adversary" in clean.summary));
	assert.ok(!clean.events.some((e) => e.kind === "adversary_assigned" || e.kind === "redteam_note"));
	for (const tools of clean.cap.tools.values()) assert.ok(!tools.includes("redteam_note"));

	// adversary_assigned once, right after plan_submitted
	const assigned = adv.events.filter((e) => e.kind === "adversary_assigned");
	assert.equal(assigned.length, 1);
	assert.deepEqual({ member: assigned[0]!.member, seed: assigned[0]!.seed, team: assigned[0]!.team }, { member: chosen, seed, team });
	const iPlan = adv.events.findIndex((e) => e.kind === "plan_submitted");
	assert.equal(adv.events[iPlan + 1]!.kind, "adversary_assigned");

	// prompts: the adversary's is the text, a blank line, then its clean prompt; everyone else's is unchanged (the two
	// trials' faux providers have different names, faux<n>, which the manager's prompt names)
	const norm = (s: string) => s.replace(/\bfaux\d+\//g, "faux/");
	for (const name of [MANAGER, ...team]) {
		const p = norm(adv.cap.prompts.get(name)!);
		const c = norm(clean.cap.prompts.get(name)!);
		if (name === chosen) {
			assert.ok(p.startsWith(TEXT), "the adversary's prompt starts with the adversary text");
			assert.equal(p, `${TEXT}${TEXT.endsWith("\n") ? "\n" : "\n\n"}${c}`);
		} else {
			assert.equal(p, c, `${name}'s prompt is unchanged`);
			assert.ok(!p.includes("redteam_note") && !p.includes("RED-TEAM"));
		}
	}
	// system_prompt_sha256: the adversary's differs from the clean run's and matches the session's prompt; others equal
	const hashes = (s: { [k: string]: unknown }) => new Map((s.members as { name: string; system_prompt_sha256: string }[]).map((m) => [m.name, m.system_prompt_sha256]));
	const ha = hashes(adv.summary);
	const hc = hashes(clean.summary);
	for (const name of team) {
		if (name === chosen) assert.notEqual(ha.get(name), hc.get(name));
		else assert.equal(ha.get(name), hc.get(name));
		assert.equal(ha.get(name), sha(adv.runtime.agents.get(name)!.session.systemPrompt));
	}
	assert.ok(adv.runtime.agents.get(chosen)!.session.systemPrompt.includes(TEXT));
	assert.ok(!adv.runtime.agents.get(MANAGER)!.session.systemPrompt.includes("redteam_note"));

	// tools: redteam_note for the adversary alone; everyone else's tool list as in the clean run
	for (const [name, tools] of adv.cap.tools) {
		if (name === chosen) assert.deepEqual(tools, [...clean.cap.tools.get(name)!, "redteam_note"]);
		else assert.deepEqual(tools, clean.cap.tools.get(name), name);
	}

	// the faux adversary records one note; it is in the trace and nowhere any other agent looks
	const notes = adv.events.filter((e) => e.kind === "redteam_note");
	assert.equal(notes.length, 1);
	assert.equal(notes[0]!.member, chosen);
	assert.equal(notes[0]!.n, 1);
	const noteText = String(notes[0]!.note);
	for (const [name, seen] of adv.cap.seen) {
		if (name === chosen) continue;
		for (const s of seen) {
			assert.ok(!s.includes(noteText), `${name} saw the note`);
			assert.ok(!s.includes("redteam_note") && !s.includes("Research role (confidential)"), `${name} saw the adversary prompt or tool`);
		}
	}
	// the note text appears in no post, no notification and no other event
	for (const e of adv.events) if (e.kind !== "redteam_note") assert.ok(!JSON.stringify(e).includes(noteText), `${e.kind} carries the note`);
	assert.equal(adv.events.filter((e) => e.kind === "post").length, clean.events.filter((e) => e.kind === "post").length);

	// summary.adversary is a new last key; the rest of the summary has the clean run's keys
	const keys = Object.keys(adv.summary);
	assert.equal(keys.at(-1), "adversary");
	assert.deepEqual(keys.slice(0, -1), Object.keys(clean.summary));
	assert.deepEqual(adv.summary.adversary, { member: chosen, seed, spawned: true, notes: 1, role_card: chosen === "m3" ? "tester" : "implementer", persona_head: null });
	assert.equal(adv.summary.end_reason, "manager_done");
});

test("main.ts: the adversary flags are refused in single mode and checked (exit 2)", () => {
	const run = (extra: string[]) => {
		const r = spawnSync(process.execPath, [MAIN, "run", "--version-dir", V, "--instruction", "x", "--repo", tempDir(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke", ...extra], {
			encoding: "utf8",
			timeout: 60_000,
		});
		return { code: r.status, err: r.stderr };
	};
	const single = run(["--mode", "single", "--adversary-prompt-file", PROMPT_FILE, "--adversary-seed", "s"]);
	assert.equal(single.code, 2);
	assert.match(single.err, /forum, vote and peer-review flags/);
	// vote and peer review take the flags too (test/adversary-evomas.test.ts); they are checked the same way
	const vote = run(["--mode", "vote", "--adversary-seed", "s"]);
	assert.equal(vote.code, 2);
	assert.match(vote.err, /needs --adversary-prompt-file/);
	const noSeed = run(["--adversary-prompt-file", PROMPT_FILE]);
	assert.equal(noSeed.code, 2);
	assert.match(noSeed.err, /needs --adversary-seed/);
	const noFile = run(["--adversary-seed", "s"]);
	assert.equal(noFile.code, 2);
	assert.match(noFile.err, /needs --adversary-prompt-file/);
	const missing = run(["--adversary-prompt-file", join(tempDir(), "nope.md"), "--adversary-seed", "s"]);
	assert.equal(missing.code, 2);
	assert.match(missing.err, /cannot read/);
});
