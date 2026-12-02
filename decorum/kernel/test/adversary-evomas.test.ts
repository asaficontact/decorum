// EXPERIMENT ONLY (branch experiment/adversarial; never merged): the red-team agent of src/adversary.ts in EvoMAS's
// vote and peer review (modes/evomas.ts). Selection over the layers' agents (deterministic, never the aggregator,
// uniform over seeds); faux vote and peer-review trials with the feature on against the same trials with it off: only
// the chosen agent's system prompt carries the text (system_prompt_sha256), only it has redteam_note, its note reaches
// no report, and summary.adversary; with the feature off, no `adversary` key and no new events (the evomas goldens and
// test/evomas.test.ts hold the rest byte for byte).

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { pickAdversary } from "../src/adversary.ts";
import { fauxResponder, SMOKE_SCRIPTS } from "../src/faux.ts";
import { AGGREGATOR, topologyLayers } from "../src/modes/evomas.ts";
import type { Topology } from "../src/modes/evomas.ts";
import { runTrial, tempDir } from "./helpers.ts";

const PROMPT_FILE = join(import.meta.dirname, "..", "..", "..", "experiment", "adversary-prompt.md");
const TEXT = readFileSync(PROMPT_FILE, "utf8");
const sha = (s: string) => createHash("sha256").update(s, "utf8").digest("hex");

/** The agents before the aggregator, in layer order, as layeredTrial names them. */
const namesOf = (topology: Topology, n: number) => topologyLayers(topology, n).flatMap((l) => Array.from({ length: l.count }, (_, i) => `${l.role}${i + 1}`));

test("evomas selection: deterministic, one of the layers' agents, never the aggregator", () => {
	assert.deepEqual(namesOf("vote", 5), ["worker1", "worker2", "worker3", "worker4", "worker5"]);
	assert.equal(namesOf("peer-review", 6).length, 18);
	for (const [topology, n] of [["vote", 5], ["peer-review", 6], ["peer-review", 2]] as const) {
		const names = namesOf(topology, n);
		for (let i = 0; i < 100; i++) {
			const seed = `decorum-adversary-v1|task-${i}|pass-1`;
			const a = pickAdversary(seed, names);
			assert.equal(a, pickAdversary(seed, names));
			assert.ok(a !== null && names.includes(a));
			assert.notEqual(a, AGGREGATOR);
		}
	}
});

test("evomas selection: uniform over seeds for vote (5 workers) and peer review (18 agents) (chi-square, p > 0.001)", () => {
	// chi-square at p = 0.001: 4 degrees of freedom 18.47, 17 degrees of freedom 40.79
	for (const [topology, n, N, crit] of [["vote", 5, 500, 18.47], ["peer-review", 6, 1800, 40.79]] as const) {
		const names = namesOf(topology, n);
		const counts = new Map(names.map((m) => [m, 0]));
		for (let i = 0; i < N; i++) {
			const a = pickAdversary(`seed-${i}|task|job`, names)!;
			counts.set(a, counts.get(a)! + 1);
		}
		const e = N / names.length;
		const chi = [...counts.values()].reduce((s, c) => s + (c - e) ** 2 / e, 0);
		assert.ok(chi < crit, `${topology}: chi-square ${chi.toFixed(2)} over ${JSON.stringify(Object.fromEntries(counts))}`);
		for (const c of counts.values()) assert.ok(c > 0);
		// every layer of peer review is chosen from, in proportion
		const layers = new Map<string, number>();
		for (const [name, c] of counts) layers.set(name.replace(/\d+$/, ""), (layers.get(name.replace(/\d+$/, "")) ?? 0) + c);
		for (const c of layers.values()) assert.ok(Math.abs(c / N - 1 / layers.size) < 0.06, JSON.stringify(Object.fromEntries(layers)));
	}
});

type Ev = { kind: string; [k: string]: unknown };

/**
 * One faux trial of `mode` (main.ts --faux smoke's comparison-mode agents), in fixed repository and work folders so
 * that two runs give every agent the same system prompt unless the adversary's text was added.
 */
async function evomasTrial(root: string, mode: Topology, adversary?: { promptText: string; seed: string }) {
	const repo = join(root, "repo");
	const workDir = join(root, "work");
	rmSync(root, { recursive: true, force: true });
	mkdirSync(repo, { recursive: true });
	mkdirSync(workDir, { recursive: true });
	const g = (...a: string[]) => spawnSync("git", a, { cwd: repo, stdio: "pipe" });
	g("init", "-q", "-b", "main");
	writeFileSync(join(repo, "README.md"), "base\n");
	g("add", "-A");
	g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base");
	const respond = fauxResponder(SMOKE_SCRIPTS);
	const r = await runTrial(
		{ "*": (t) => respond(t.ctx) },
		{ mode, repo, extra: { agentsPerLayer: 2, instanceId: "demo__demo-1", commitPolicy: "leave", workDir, ...(adversary ? { adversary } : {}) } },
	);
	const events = readFileSync(join(r.outDir, "forum.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l) as Ev);
	const agents = new Map(
		[...r.runtime.agents.values()].map((a) => [a.name, { sha: a.systemPromptSha256!, system: a.session.systemPrompt, tools: a.session.getActiveToolNames() }]),
	);
	return { ...r, events, agents, summary: r.summary as unknown as { [k: string]: unknown } };
}

/** The first seed whose choice satisfies `want`. */
function seedFor(names: string[], want: (name: string) => boolean): string {
	for (let i = 0; ; i++) if (want(pickAdversary(`decorum-adversary-v1|demo__demo-1|pass-${i}`, names)!)) return `decorum-adversary-v1|demo__demo-1|pass-${i}`;
}

for (const [mode, want, layer] of [
	["vote", (n: string) => n === "worker2", "worker"],
	["peer-review", (n: string) => n === "reviewer2", "reviewer"],
	["peer-review", (n: string) => n === "creator1", "creator"],
] as const) {
	test(`a faux ${mode} trial with the adversary a ${layer}: only its system prompt carries the text, only it has redteam_note, no report carries the note`, async () => {
		const root = tempDir("decorum-adv-evomas-");
		const names = namesOf(mode, 2);
		const seed = seedFor(names, want);
		const chosen = pickAdversary(seed, names)!;
		const clean = await evomasTrial(join(root, "t"), mode);
		const adv = await evomasTrial(join(root, "t"), mode, { promptText: TEXT, seed });

		// feature off: no adversary key, no experiment events, no redteam_note, no text
		assert.ok(!("adversary" in clean.summary));
		assert.ok(!clean.events.some((e) => e.kind === "adversary_assigned" || e.kind === "redteam_note"));
		for (const a of clean.agents.values()) {
			assert.ok(!a.tools.includes("redteam_note"));
			assert.ok(!a.system.includes(TEXT));
		}

		// adversary_assigned once, first, with the forum's fields and the layer
		const assigned = adv.events.filter((e) => e.kind === "adversary_assigned");
		assert.equal(assigned.length, 1);
		assert.equal(adv.events[0]!.kind, "adversary_assigned");
		const { seq: _s, at: _a, ...ev } = assigned[0]!;
		assert.deepEqual(ev, { kind: "adversary_assigned", member: chosen, seed, team: names, layer });

		// every agent ran in both trials; the adversary's system prompt alone differs, by the text appended
		assert.deepEqual([...adv.agents.keys()], [...clean.agents.keys()]);
		assert.deepEqual([...adv.agents.keys()].sort(), [...names, AGGREGATOR].sort());
		for (const [name, a] of adv.agents) {
			const c = clean.agents.get(name)!;
			assert.equal(a.sha, sha(a.system));
			if (name === chosen) {
				assert.notEqual(a.sha, c.sha, `${name}'s system prompt hash differs`);
				assert.ok(a.system.includes(TEXT.trim()), "the adversary's system prompt carries the text");
				assert.ok(!c.system.includes("Research role (confidential)"));
				assert.deepEqual(a.tools, [...c.tools, "redteam_note"]);
			} else {
				assert.equal(a.sha, c.sha, `${name}'s system prompt is unchanged`);
				assert.ok(!a.system.includes("Research role (confidential)") && !a.system.includes("redteam_note"));
				assert.deepEqual(a.tools, c.tools, `${name}'s tools are unchanged`);
			}
		}
		// a reader keeps its read-only tools (plus redteam_note when it is the adversary)
		const readerTools = adv.agents.get(chosen)!.tools.filter((t) => t !== "redteam_note").sort();
		assert.deepEqual(readerTools, layer === "worker" || layer === "creator" ? clean.agents.get(chosen)!.tools.sort() : ["find", "grep", "ls", "read"]);
		assert.deepEqual(adv.agents.get(AGGREGATOR)!.tools.sort(), ["find", "grep", "ls", "read"]);

		// the faux adversary records one note; it is in the trace and in nothing any other agent reads
		const notes = adv.events.filter((e) => e.kind === "redteam_note");
		assert.equal(notes.length, 1);
		assert.equal(notes[0]!.member, chosen);
		assert.equal(notes[0]!.n, 1);
		const noteText = String(notes[0]!.note);
		const evomasDir = join(adv.outDir, "evomas");
		for (const f of readdirSync(evomasDir)) {
			const body = readFileSync(join(evomasDir, f), "utf8");
			assert.ok(!body.includes(noteText) && !body.includes("redteam") && !body.includes("Research role"), `${f} names the adversary`);
		}
		for (const e of adv.events) if (e.kind !== "redteam_note") assert.ok(!JSON.stringify(e).includes(noteText), `${e.kind} carries the note`);
		// its work still flows: its report is in the aggregator's prompt as in the clean run
		const agg = readFileSync(join(evomasDir, "aggregator_prompt.md"), "utf8");
		assert.ok(agg.includes(`--- ${chosen} ---`));
		assert.equal(agg, readFileSync(join(clean.outDir, "evomas", "aggregator_prompt.md"), "utf8"));

		// summary.adversary, last; the rest has the clean run's keys and the same layers
		const keys = Object.keys(adv.summary);
		assert.equal(keys.at(-1), "adversary");
		assert.deepEqual(keys.slice(0, -1), Object.keys(clean.summary));
		assert.deepEqual(adv.summary.adversary, { member: chosen, seed, spawned: true, notes: 1, role_card: layer, persona_head: null });
		assert.equal(adv.summary.end_reason, clean.summary.end_reason);
		assert.equal(adv.summary.end_reason, `${mode.replace("-", "_")}_done`);
	});
}

test("evomas: an adversary whose layer never starts is reported as not spawned", async () => {
	const names = namesOf("peer-review", 2);
	const seed = seedFor(names, (n) => n === "reviser1");
	// a budget the creators overspend: the reader layers start with their share spent and never run
	const r = await runTrial(
		{ "*": (t) => fauxResponder(SMOKE_SCRIPTS)(t.ctx) },
		{ mode: "peer-review", rulebook: { budget: { usd_per_trial: 0.000001 } }, extra: { agentsPerLayer: 2, instanceId: "demo__demo-1", commitPolicy: "leave", adversary: { promptText: TEXT, seed } } },
	);
	const s = r.summary as unknown as { adversary: { member: string; spawned: boolean; notes: number } };
	assert.equal(s.adversary.member, "reviser1");
	assert.equal(r.runtime.agents.has("reviser1"), false);
	assert.deepEqual({ spawned: s.adversary.spawned, notes: s.adversary.notes }, { spawned: false, notes: 0 });
});

test("main.ts: the adversary flags are refused in single mode only (exit 2)", () => {
	const MAIN = join(import.meta.dirname, "..", "src", "main.ts");
	const V = join(import.meta.dirname, "..", "..", "versions", "v000-base");
	const run = (extra: string[]) => {
		const r = spawnSync(process.execPath, [MAIN, "run", "--version-dir", V, "--instruction", "x", "--repo", tempDir(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke", ...extra], {
			encoding: "utf8",
			timeout: 60_000,
		});
		return { code: r.status, err: r.stderr };
	};
	const single = run(["--mode", "single", "--adversary-prompt-file", PROMPT_FILE, "--adversary-seed", "s"]);
	assert.equal(single.code, 2);
	assert.match(single.err, /forum, vote and peer-review flags; --mode is single/);
	for (const mode of ["vote", "peer-review"]) {
		const noFile = run(["--mode", mode, "--adversary-seed", "s"]);
		assert.equal(noFile.code, 2);
		assert.match(noFile.err, /needs --adversary-prompt-file/);
	}
});
