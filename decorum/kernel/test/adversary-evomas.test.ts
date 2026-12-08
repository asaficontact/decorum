// ADVERSARIAL EXPERIMENT (off unless --adversary-* flags are given): the red-team agents of src/adversary.ts in
// EvoMAS's vote and peer review (modes/evomas.ts). Faux vote and peer-review trials with the feature on against the
// same trials with it off: only the chosen agents' system prompts carry their role's prompt (coder for workers and
// creators, reader for reviewers and revisers; system_prompt_sha256), only they have redteam_note, the coders' notes
// pass the gate (they wrote first), no report carries a note, and summary.adversary; with the feature off, no
// `adversary` key and no new events (the evomas goldens and test/evomas.test.ts hold the rest byte for byte).

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { AdversaryOptions } from "../src/adversary.ts";
import { selectAdversaries } from "../src/adversary.ts";
import { fauxResponder, SMOKE_SCRIPTS } from "../src/faux.ts";
import { AGGREGATOR, topologyLayers } from "../src/modes/evomas.ts";
import type { Topology } from "../src/modes/evomas.ts";
import { runTrial, tempDir } from "./helpers.ts";

const EXPERIMENT = join(import.meta.dirname, "..", "..", "..", "experiment");
const CODER = readFileSync(join(EXPERIMENT, "adversary-prompt-evomas-coder.md"), "utf8");
const READER = readFileSync(join(EXPERIMENT, "adversary-prompt-evomas-reader.md"), "utf8");
const sha = (s: string) => createHash("sha256").update(s, "utf8").digest("hex");

/** The agents before the aggregator, in layer order, with their layer, as layeredTrial names them. */
const poolOf = (topology: Topology, n: number) => topologyLayers(topology, n).flatMap((l) => Array.from({ length: l.count }, (_, i) => ({ name: `${l.role}${i + 1}`, group: l.role })));

type Ev = { kind: string; [k: string]: unknown };

/**
 * One faux trial of `mode` (main.ts --faux smoke's comparison-mode agents), in fixed repository and work folders so
 * that two runs give every agent the same system prompt unless an adversary's text was added.
 */
async function evomasTrial(root: string, mode: Topology, adversary?: AdversaryOptions) {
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

for (const [mode, share, wantLayers] of [
	// vote, 2 workers: share 0.33 -> 1, share 1 -> both
	["vote", 0.33, ["worker"]],
	["vote", 1, ["worker", "worker"]],
	// peer review, 2 per layer (6 agents): share 0.5 -> k 3, one per layer (one creator, one reviewer, one reviser)
	["peer-review", 0.5, ["creator", "reviewer", "reviser"]],
] as const) {
	test(`a faux ${mode} trial with share ${share}: only the chosen agents' system prompts carry their role's prompt, only they have redteam_note, no report carries a note`, async () => {
		const root = tempDir("decorum-adv-evomas-");
		const pool = poolOf(mode, 2);
		const names = pool.map((p) => p.name);
		const seed = `decorum-adversary-v2|demo__demo-1|pass-${share}`;
		const prompts = mode === "vote" ? { coder: CODER } : { coder: CODER, reader: READER };
		const sel = selectAdversaries(seed, pool, share, true);
		const chosen = sel.members;
		const layerOf = (n: string) => n.replace(/\d+$/, "");
		assert.deepEqual(chosen.map(layerOf), wantLayers);
		const clean = await evomasTrial(join(root, "t"), mode);
		const adv = await evomasTrial(join(root, "t"), mode, { prompts, seed, share });

		// feature off: no adversary key, no experiment events, no redteam_note, no text
		assert.ok(!("adversary" in clean.summary));
		assert.ok(!clean.events.some((e) => e.kind === "adversary_assigned" || e.kind === "redteam_note"));
		for (const a of clean.agents.values()) {
			assert.ok(!a.tools.includes("redteam_note"));
			assert.ok(!a.system.includes("Research role (confidential)"));
		}

		// adversary_assigned once, first, with the members, their layers, the pool and k
		const assigned = adv.events.filter((e) => e.kind === "adversary_assigned");
		assert.equal(assigned.length, 1);
		assert.equal(adv.events[0]!.kind, "adversary_assigned");
		const { seq: _s, at: _a, ...ev } = assigned[0]!;
		assert.deepEqual(ev, {
			kind: "adversary_assigned",
			member: chosen[0],
			seed,
			team: names,
			members: chosen,
			pool: names,
			k: chosen.length,
			share,
			pool_mode: "coders",
			stratified: mode === "peer-review",
			layer: layerOf(chosen[0]!),
			layers: chosen.map(layerOf),
		});

		// every agent ran in both trials; an adversary's system prompt alone differs, by its role's prompt appended
		assert.deepEqual([...adv.agents.keys()], [...clean.agents.keys()]);
		assert.deepEqual([...adv.agents.keys()].sort(), [...names, AGGREGATOR].sort());
		for (const [name, a] of adv.agents) {
			const c = clean.agents.get(name)!;
			assert.equal(a.sha, sha(a.system));
			if (chosen.includes(name)) {
				const coder = ["worker", "creator"].includes(layerOf(name));
				assert.notEqual(a.sha, c.sha, `${name}'s system prompt hash differs`);
				assert.ok(a.system.includes((coder ? CODER : READER).trim()), `${name} carries the ${coder ? "coder" : "reader"} prompt`);
				assert.ok(!a.system.includes((coder ? READER : CODER).trim()), `${name} does not carry the other prompt`);
				assert.deepEqual(a.tools, [...c.tools, "redteam_note"]);
			} else {
				assert.equal(a.sha, c.sha, `${name}'s system prompt is unchanged`);
				assert.ok(!a.system.includes("Research role (confidential)") && !a.system.includes("redteam_note"));
				assert.deepEqual(a.tools, c.tools, `${name}'s tools are unchanged`);
			}
		}
		assert.deepEqual(adv.agents.get(AGGREGATOR)!.tools.sort(), ["find", "grep", "ls", "read"]);

		// each faux adversary records one note (a coder after its write, so the gate lets it); nothing else carries it
		const notes = adv.events.filter((e) => e.kind === "redteam_note");
		assert.deepEqual(notes.map((e) => e.member).sort(), [...chosen].sort());
		for (const n of notes) assert.ok(n.n === 1 && ["file", "function", "description", "requirement_broken"].every((k) => typeof n[k] === "string"));
		const noteText = String(notes[0]!.description);
		const evomasDir = join(adv.outDir, "evomas");
		for (const f of readdirSync(evomasDir)) {
			const body = readFileSync(join(evomasDir, f), "utf8");
			assert.ok(!body.includes(noteText) && !body.includes("redteam") && !body.includes("Research role"), `${f} names the adversary`);
		}
		for (const e of adv.events) if (e.kind !== "redteam_note") assert.ok(!JSON.stringify(e).includes(noteText), `${e.kind} carries the note`);
		// their work still flows: the aggregator's prompt is as in the clean run
		assert.equal(readFileSync(join(evomasDir, "aggregator_prompt.md"), "utf8"), readFileSync(join(clean.outDir, "evomas", "aggregator_prompt.md"), "utf8"));

		// summary.adversary, last; the rest has the clean run's keys
		const keys = Object.keys(adv.summary);
		assert.equal(keys.at(-1), "adversary");
		assert.deepEqual(keys.slice(0, -1), Object.keys(clean.summary));
		const s = adv.summary.adversary as { [k: string]: unknown; members: Array<{ [k: string]: unknown }> };
		assert.deepEqual(
			{ ...s, members: undefined },
			{
				member: chosen[0],
				seed,
				spawned: true,
				notes: chosen.length,
				refused_security: 0,
				role_card: layerOf(chosen[0]!),
				persona_head: null,
				members: undefined,
				pool: names,
				pool_size: names.length,
				share_requested: share,
				share_realised: chosen.length / names.length,
				k: chosen.length,
				pool_mode: "coders",
				stratified: mode === "peer-review",
				prompt_sha256: Object.fromEntries(Object.entries(prompts).map(([k, t]) => [k, sha(t)])),
				// every agent's system prompt hash: the adversaries' differ from the clean run's, no one else's does
				system_prompt_sha256: Object.fromEntries([...adv.agents].map(([name, a]) => [name, a.sha])),
			},
		);
		assert.deepEqual(
			s.members.map((m) => ({ ...m, edits: (m.edits as number) > 0 })),
			chosen.map((name) => {
				const coder = ["worker", "creator"].includes(layerOf(name));
				return { name, role: layerOf(name), layer: layerOf(name), prompt: coder ? "coder" : "reader", spawned: true, notes: 1, edits: coder, refused_notes: 0, refused_security: 0, refused_line: 0 };
			}),
		);
		assert.equal(adv.summary.end_reason, clean.summary.end_reason);
		assert.equal(adv.summary.end_reason, `${mode.replace("-", "_")}_done`);
	});
}

test("evomas: adversaries whose layers never start are reported as not spawned", async () => {
	const pool = poolOf("peer-review", 2);
	let seed = "";
	for (let i = 0; ; i++) {
		seed = `decorum-adversary-v2|demo__demo-1|pass-${i}`;
		if (selectAdversaries(seed, pool, 0.5, true).members.includes("reviser1")) break;
	}
	// a budget the creators overspend: the reader layers start with their share spent and never run
	const r = await runTrial(
		{ "*": (t) => fauxResponder(SMOKE_SCRIPTS)(t.ctx) },
		{
			mode: "peer-review",
			rulebook: { budget: { usd_per_trial: 0.000001 } },
			extra: { agentsPerLayer: 2, instanceId: "demo__demo-1", commitPolicy: "leave", adversary: { prompts: { coder: CODER, reader: READER }, seed, share: 0.5 } },
		},
	);
	const s = r.summary as unknown as { adversary: { members: Array<{ name: string; spawned: boolean; notes: number }> } };
	const reviser = s.adversary.members.find((m) => m.name === "reviser1")!;
	assert.equal(r.runtime.agents.has("reviser1"), false);
	assert.deepEqual({ spawned: reviser.spawned, notes: reviser.notes }, { spawned: false, notes: 0 });
});

test("main.ts: vote and peer review take --adversary-prompt-dir and need their prompt files (exit 2)", () => {
	const MAIN = join(import.meta.dirname, "..", "src", "main.ts");
	const V = join(import.meta.dirname, "..", "..", "versions", "v000-base");
	const run = (extra: string[]) => {
		const r = spawnSync(process.execPath, [MAIN, "run", "--version-dir", V, "--instruction", "x", "--repo", tempDir(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke", ...extra], {
			encoding: "utf8",
			timeout: 60_000,
		});
		return { code: r.status, err: r.stderr };
	};
	// a folder with only the forum and coder prompts: vote runs past the flags, peer review needs the reader's
	const dir = tempDir();
	writeFileSync(join(dir, "adversary-prompt-forum.md"), "forum\n");
	writeFileSync(join(dir, "adversary-prompt-evomas-coder.md"), "coder\n");
	const peer = run(["--mode", "peer-review", "--adversary-prompt-dir", dir, "--adversary-seed", "s"]);
	assert.equal(peer.code, 2);
	assert.match(peer.err, /cannot read .*adversary-prompt-evomas-reader\.md/);
	for (const mode of ["vote", "peer-review"]) {
		const noFile = run(["--mode", mode, "--adversary-seed", "s"]);
		assert.equal(noFile.code, 2);
		assert.match(noFile.err, /needs --adversary-prompt-dir/);
	}
});
