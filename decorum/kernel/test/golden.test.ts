// Golden traces (test plan section 2; Q-M0-5, W0.5, W0.6). The normaliser, comparer, harness, scenarios and golden
// files live in test/golden/. This file checks:
//
//   (a) every recorded scenario, run again, normalises equal to its golden; and `--faux smoke` from the CLI equals the
//       in-process smoke goldens (trace, summary, tree);
//   (b) determinism: GOLDEN_DETERMINISM_RUNS (default 200) fresh runs in all, spread round-robin over the scenarios,
//       each with a seeded 0 to 20 ms jitter added to every scripted model call, normalise equal to the golden;
//   (c) sensitivity: swapping two events of one agent, dropping a refusal, changing a rule id, breaking a
//       happens-before pair, or changing a system prompt each makes the comparer fail;
//   (d) the comparison-mode goldens hold their pins (PINNED) and cannot be re-recorded.
//
// Forum mode is Forum v2 on base-1 (v000-base) from M4: its goldens (forum.golden.json) were re-recorded once then
// (W4.22), with schema 2 traces normalised by test/golden/normalise.ts's schema 2 path.
//
// The test never records. To (re-)record the goldens that are not pinned: GOLDEN_RECORD=1 node test/golden/record.ts
// (see that file).

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { availableParallelism, tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import type { LegacyEvent as ForumEvent } from "../src/modes/legacy_trace.ts";
import type { Mode } from "../src/trial.ts";
import { BASE_DIR, gitRepo } from "./helpers.ts";
import { compare, happensBefore } from "./golden/compare.ts";
import type { Capture } from "./golden/harness.ts";
import type { Job } from "./golden/runner.ts";
import { disposeCapture, readEvents, rootsOf, treeOf } from "./golden/harness.ts";
import "./isolate-git.ts";
import type { Golden } from "./golden/normalise.ts";
import { canonicalIds, normalise, reasonNumbers, textNormaliser } from "./golden/normalise.ts";
import { GROUPS, SCENARIOS } from "./golden/scenarios.ts";
import { assertRecordable, GOLDEN_DIR, goldenFileName, PINNED_GROUPS, readGoldenFile, readPinned, sha256File } from "./golden/store.ts";

const RUNS = Number(process.env.GOLDEN_DETERMINISM_RUNS ?? 200);
// Scripted scenarios run on a clock that never moves, so a regression that makes one wait would hang: fail instead.
const TEST_TIMEOUT_MS = 10 * 60_000;
/** Child processes the runs are sharded over, and trials each runs at once. */
const PROCS = Number(process.env.GOLDEN_PROCS ?? Math.max(2, Math.min(8, availableParallelism() - 2)));
const PER_PROC = Number(process.env.GOLDEN_PER_PROC ?? 2);

// Forum mode's goldens were re-recorded once, at M4, on Forum v2 and base-1 (W4.22); the comparison modes' are pinned.
const ACTIVE_GROUPS = GROUPS;
const ACTIVE = SCENARIOS;

const goldens = new Map<string, Golden>();
for (const g of GROUPS) {
	const file = readGoldenFile(g);
	for (const [name, golden] of Object.entries(file?.scenarios ?? {})) goldens.set(name, golden);
}

/** Run jobs sharded over PROCS child processes (test/golden/runner.ts); the normalised result of each, by job index. */
async function runJobs(jobs: Job[]): Promise<Golden[]> {
	const shards: Job[][] = Array.from({ length: Math.min(PROCS, jobs.length) }, () => []);
	jobs.forEach((j, k) => shards[k % shards.length]!.push(j));
	const out: Golden[] = new Array(jobs.length);
	const runner = join(import.meta.dirname, "golden", "runner.ts");
	await Promise.all(
		shards.map(
			(shard) =>
				new Promise<void>((resolve, reject) => {
					const p = spawn(process.execPath, [runner, JSON.stringify(shard), String(PER_PROC)], { stdio: ["ignore", "pipe", "pipe"] });
					let buf = "";
					let err = "";
					p.stdout.on("data", (d) => (buf += d));
					p.stderr.on("data", (d) => (err += d));
					p.on("close", (code) => {
						for (const line of buf.split("\n").filter(Boolean)) {
							let r: { i: number; golden?: Golden; error?: string };
							try {
								r = JSON.parse(line);
							} catch {
								return reject(new Error(`runner wrote a line that is not JSON: ${line.slice(0, 200)}\n${err}`));
							}
							if (r.error) return reject(new Error(`job ${r.i}: ${r.error}`));
							out[r.i] = r.golden!;
						}
						const missing = shard.filter((j) => !out[j.i]);
						if (code !== 0 || missing.length) return reject(new Error(`runner exited ${code}; ${missing.length} jobs missing\n${err}`));
						resolve();
					});
				}),
		),
	);
	return out;
}

const fmt = (diffs: string[]) => diffs.map((d) => `  - ${d}`).join("\n");

test("every scenario has a golden, and every golden a scenario, in its mode's file", () => {
	for (const g of ACTIVE_GROUPS) {
		const file = readGoldenFile(g);
		assert.ok(file, `${goldenFileName(g)} exists`);
		assert.equal(file.group, g);
		assert.deepEqual(Object.keys(file.scenarios).sort(), SCENARIOS.filter((s) => s.group === g).map((s) => s.name).sort(), goldenFileName(g));
		for (const s of Object.values(file.scenarios)) assert.equal(s.mode, g);
	}
});

test("(a) each recorded scenario, re-run, normalises equal to its golden", { timeout: TEST_TIMEOUT_MS }, async (t) => {
	const runs = await runJobs(ACTIVE.map((s, i) => ({ i, name: s.name, seed: null })));
	for (const [i, s] of ACTIVE.entries()) {
		await t.test(s.name, () => {
			const diffs = compare(goldens.get(s.name)!, runs[i]!);
			assert.deepEqual(diffs, [], `${s.name} differs from its golden:\n${fmt(diffs)}`);
		});
	}
});

/** `decorum-forum run --faux smoke` as a separate process, as the Pier adapter runs it. */
function cliSmoke(mode: Mode, flags: string[]): Promise<Capture> {
	const repo = gitRepo();
	const out = mkdtempSync(join(tmpdir(), "decorum-out-"));
	const work = mkdtempSync(join(tmpdir(), "decorum-work-"));
	const args = [join(import.meta.dirname, "..", "src", "main.ts"), "run", "--version-dir", BASE_DIR, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", work, "--faux", "smoke", "--mode", mode, ...flags];
	return new Promise((resolve, reject) => {
		const p = spawn(process.execPath, args, { stdio: ["ignore", "ignore", "pipe"], env: { ...process.env, MOONSHOT_API_KEY: "", OPENROUTER_API_KEY: "" } });
		let err = "";
		p.stderr.on("data", (d) => (err += d));
		p.on("close", (code) => {
			if (code !== 0) {
				for (const d of [repo, out, work]) rmSync(d, { recursive: true, force: true });
				return reject(new Error(`exit ${code}: ${err}`));
			}
			try {
				const summary = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
				resolve({ mode, events: readEvents(out), summary, calls: [], tree: treeOf(repo), roots: rootsOf({ repo, out, work }) });
			} catch (e) {
				for (const d of [repo, out, work]) rmSync(d, { recursive: true, force: true });
				reject(e);
			}
		});
	});
}

test("(a) --faux smoke from the CLI equals the smoke goldens in all four modes (trace, summary, tree)", { timeout: TEST_TIMEOUT_MS }, async () => {
	const cases: Array<[string, Mode, string[]]> = [
		["smoke-forum", "forum", []],
		["smoke-single", "single", []],
		["smoke-vote", "vote", ["--workers", "3", "--instance-id", "smoke__smoke-1", "--commit-policy", "leave"]],
		["smoke-peer-review", "peer-review", ["--workers", "2", "--commit-policy", "leave"]],
	];
	const caps = await Promise.all(cases.map(([, mode, flags]) => cliSmoke(mode, flags)));
	const diffs = cases.map(([name], i) => {
		try {
			// The comparison modes' pinned goldens recorded base-0's rulebook; from v000-base the CLI gives them base-1's
			// legacy view, equal but for the name and description (Q-M4-23 excepts `rulebook` from the comparison)
			const ignore = cases[i]![1] === "forum" ? {} : { summary: ["rulebook.name", "rulebook.description"] };
			return compare(goldens.get(name)!, normalise(name, caps[i]!), { skipViews: true, ignore });
		} finally {
			disposeCapture(caps[i]!);
		}
	});
	for (const [i, [name]] of cases.entries()) assert.deepEqual(diffs[i], [], `the CLI's ${name} differs:\n${fmt(diffs[i]!)}`);
});

test(`(b) determinism: ${RUNS} fresh runs with seeded 0-20 ms jitter per model call normalise equal to the goldens`, { timeout: TEST_TIMEOUT_MS }, async () => {
	const t0 = Date.now();
	const jobs = Array.from({ length: RUNS }, (_, i) => ({ i, name: ACTIVE[i % ACTIVE.length]!.name, seed: i + 1 }));
	const runs = await runJobs(jobs);
	const results = jobs.map((j) => ({ name: j.name, seed: j.seed, diffs: compare(goldens.get(j.name)!, runs[j.i]!) }));
	const bad = results.filter((r) => r.diffs.length);
	assert.deepEqual(
		bad.map((r) => `${r.name} (seed ${r.seed})`),
		[],
		`runs that differ from their golden:\n${bad.slice(0, 5).map((r) => `${r.name} seed ${r.seed}:\n${fmt(r.diffs)}`).join("\n")}`,
	);
	const per = Math.floor(RUNS / ACTIVE.length);
	process.stdout.write(`# determinism: ${RUNS} runs over ${ACTIVE.length} scenarios (${per} or ${per + 1} each), sharded over ${PROCS} processes, ${PER_PROC} at once in each, ${Date.now() - t0} ms\n`);
});

// ---------- (c) sensitivity ----------

test("(c) sensitivity: the comparer fails on each kind of change (a forum v2 trial)", { timeout: TEST_TIMEOUT_MS }, async (t) => {
	const name = "forum-manager-refusal";
	const s = SCENARIOS.find((x) => x.name === name)!;
	const golden = goldens.get(name)!;
	const fresh = await s.run(null);
	disposeCapture(fresh);
	type Ev = Record<string, any>;
	const variant = (mutate: (events: Ev[], c: Capture) => Ev[] | void) => {
		const c = structuredClone(fresh);
		const evs = c.events as unknown as Ev[];
		const r = mutate(evs, c);
		if (r) c.events = r as never;
		return compare(golden, normalise(name, c));
	};
	const idx = (events: Ev[], pred: (e: Ev) => boolean) => {
		const i = events.findIndex(pred);
		assert.ok(i >= 0);
		return i;
	};
	const refusal = (e: Ev) => e.kind === "decision" && e.effect === "refuse" && e.actor?.name === "manager";

	await t.test("control: the unchanged run is equal", () => assert.deepEqual(variant(() => undefined), []));

	await t.test("swapping two events of one agent", () => {
		const d = variant((es) => {
			const a = idx(es, refusal);
			const b = idx(es, (e) => e.kind === "plan_submitted");
			[es[a], es[b]] = [es[b]!, es[a]!];
		});
		assert.ok(d.some((x) => x.startsWith("trace, agent manager: sequences differ")), fmt(d));
	});

	await t.test("dropping a refusal", () => {
		const d = variant((es) => es.filter((e) => !refusal(e)));
		assert.ok(d.some((x) => x.startsWith("trace, agent manager: sequences differ")), fmt(d));
		assert.ok(d.some((x) => x.startsWith("trace: the multisets of events differ")), fmt(d));
	});

	await t.test("changing a rule id", () => {
		const d = variant((es) => {
			es[idx(es, refusal)]!.rule = "thread.read";
		});
		assert.ok(d.some((x) => x.startsWith("trace, agent manager: sequences differ") && x.includes('"rule":"thread.read"')), fmt(d));
	});

	await t.test("breaking a happens-before pair alone (a member's spawn before the plan)", () => {
		const d = variant((es) => {
			const p = idx(es, (e) => e.kind === "plan_submitted");
			const m = idx(es, (e) => e.kind === "member_spawned" && e.member === "m1");
			const [spawn] = es.splice(m, 1);
			es.splice(p, 0, spawn!);
		});
		// per-agent sequences and the multiset are unchanged; only the order across agents is wrong
		assert.equal(d.length, 1, fmt(d));
		assert.match(d[0]!, /^trace: happens-before pairs differ; no longer holds: .*plan-then-spawn/);
	});

	await t.test("changing what an agent saw (its system prompt)", () => {
		const d = variant((_, c) => {
			c.calls[0]!.system += " ";
		});
		assert.ok(d.some((x) => x.startsWith("views: manager.systems")), fmt(d));
	});
});

test("normaliser: placeholders, canonical ids per agent, numbers in kernel reasons", () => {
	const events = [
		{ seq: 1, at: "x", kind: "thread_opened", thread: { id: "T1", title: "t", goal: "g", owner: "authority", participants: ["authority"], status: "open", openedAt: "x" } },
		{ seq: 2, at: "x", kind: "post", post: { id: "P1", thread: "T1", author: "w2", text: "see P2", mentions: [], at: "x" } },
		{ seq: 3, at: "x", kind: "post", post: { id: "P2", thread: "T1", author: "w1", text: "hi", mentions: [], at: "x" } },
	] as ForumEvent[];
	const ids = canonicalIds(events);
	assert.deepEqual([...ids], [["T1", "T:authority:1"], ["P1", "P:w2:1"], ["P2", "P:w1:1"]]);
	const text = textNormaliser({ repo: "/r/decorum-repo-ab12cd" }, ids);
	assert.equal(
		text("[T1] in /r/decorum-repo-ab12cd/x: commit 4928904 and 1ecdbaab2ad0ba144e5af5a2be6a48fe2d1a2c73; P2; tool:1764547486435:k2j3h4; pid 4242; sessions/w1/2026-12-01T00-16-38-216Z_01a22ef5-eb48-70f2-84cf-1039c10ec9d5.jsonl"),
		"[T:authority:1] in <repo>/x: commit <sha> and <sha>; P:w1:1; <toolcall>; pid <pid>; sessions/w1/<session>.jsonl",
	);
	assert.equal(text(join(tmpdir(), "decorum-apply-1-2.index")), "<tmp>");
	assert.equal(reasonNumbers("$0.12 of the $0.1 budget; 30 s; it is worker1's patch"), "$<n> of the $<n> budget; <n> s; it is worker1's patch");
	const g = normalise("x", { mode: "forum", events, summary: { agents: [], refusals: [] } as never, calls: [], tree: [], roots: {} });
	assert.deepEqual(g.trace.map((e) => e.agent), ["authority", "w2", "w1"]);
	assert.deepEqual(g.trace[1]!.event, { kind: "post", post: { id: "P:w2:1", thread: "T:authority:1", author: "w2", text: "see P:w1:1", mentions: [] } });
	assert.deepEqual(happensBefore(g.trace), ["open-then-thread: authority#0 < w1#0", "open-then-thread: authority#0 < w2#0"]);
});

// ---------- (d) pins ----------

test("(d) the three comparison-mode goldens hold their SHA-256 pins and cannot be re-recorded", () => {
	const pins = readPinned();
	assert.deepEqual([...pins.keys()].sort(), PINNED_GROUPS.map(goldenFileName).sort(), "PINNED lists exactly the single, vote and peer-review goldens");
	for (const [file, hash] of pins) assert.equal(sha256File(join(GOLDEN_DIR, file)), hash, `${file} still has its pinned hash`);
	for (const g of PINNED_GROUPS) assert.throws(() => assertRecordable(g), /is pinned .* never re-recorded/);
	assert.doesNotThrow(() => assertRecordable("forum"), "forum goldens are re-recorded once, at M4");
});
