// The event-and-state corpus (W6.2; P1 07 E-8; Q-M6-3): the committed corpus holds every hook, at least 20 pairs for
// each hook that fires more than once per trial, and only pairs whose event and state view validate against the API
// types; the recorder (test/golden/corpus.ts) records one pair per raise through HookBus.observe and the observer rule,
// with the observer's traces removed; a recording from the gate's scripted scenarios meets E-8.
//
// The last test records from real scripted forum trials, so it needs forum v2 (M4 stream C); the others drive a fake
// forum runtime (test/bus-fixtures.ts) or read the committed file.

import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import type { HookName } from "../src/api.ts";
import { HOOKS } from "../src/api.ts";
import { GATE_SCENARIOS } from "../src/gate_scenarios.ts";
import { checkVersion } from "../src/hooks.ts";
import { loadRuleSource } from "../src/sandbox.ts";
import { makeEvent } from "../src/testing.ts";
import { baseRule, fakeRuntime, team, takeFakes } from "./bus-fixtures.ts";
import {
	BASE_VERSION,
	CORPUS_FILE,
	corpusProblems,
	CorpusRecorder,
	keptProblems,
	MIN_PER_HOOK,
	observedVersion,
	observerRuleSource,
	OBSERVER_KEY,
	ONCE_HOOKS,
	readCorpus,
	recordCorpus,
	selectEntries,
	type CorpusEntry,
} from "./golden/corpus.ts";
import "./isolate-git.ts";

test("Q-M6-3: corpus.jsonl holds every hook, at least 20 pairs for each hook that fires more than once per trial, and valid pairs", () => {
	const entries = readCorpus(CORPUS_FILE);
	assert.deepEqual(corpusProblems(entries), []);
	const hooks = new Set(entries.map((e) => e.hook));
	assert.deepEqual([...HOOKS].filter((h) => !hooks.has(h)), [], "every hook appears");
	for (const h of HOOKS.filter((x) => !ONCE_HOOKS.includes(x))) assert.ok(entries.filter((e) => e.hook === h).length >= MIN_PER_HOOK, h);
	// the observer rule left no trace in the recorded states
	assert.ok(!readFileSync(CORPUS_FILE, "utf8").includes(OBSERVER_KEY));
	// every scenario contributed
	assert.deepEqual(GATE_SCENARIOS.map((s) => s.name).filter((n) => !entries.some((e) => e.scenario === n)), []);
});

test("corpusProblems: a missing hook, too few pairs, and a malformed event or state are reported", () => {
	const good = readCorpus(CORPUS_FILE);
	const noTick = good.filter((e) => e.hook !== "clock.tick");
	assert.ok(corpusProblems(noTick).includes("no pair for clock.tick"));
	const fewTicks = [...noTick, ...good.filter((e) => e.hook === "clock.tick").slice(0, 3)];
	assert.ok(corpusProblems(fewTicks).some((p) => p.startsWith("clock.tick: 3 pairs")));
	const first = good[0]!;
	const broken: CorpusEntry[] = [
		{ ...first, event: { ...first.event, actor: "m1" } as never },
		{ ...first, state: { ...first.state, plan: [] } as never },
	];
	const problems = corpusProblems(broken);
	assert.ok(problems.some((p) => p.includes("event.actor is not an Actor")), problems.join("\n"));
	assert.ok(problems.some((p) => p.includes("state.plan is array")), problems.join("\n"));
});

test("W6.2: the recorder gets one pair per raise (probes included) from the observer rule, through HookBus.observe, without the observer's traces", () => {
	const observer = loadRuleSource(observerRuleSource(), null);
	assert.equal(observer.info.key, OBSERVER_KEY);
	assert.deepEqual([...observer.info.hooks].sort(), [...HOOKS].sort());
	const f = fakeRuntime([observer, baseRule("task.close")], { [OBSERVER_KEY]: true, "task.close": "self" });
	team(f, ["m1", "working"]);
	const recorder = new CorpusRecorder();
	f.bus.observe(recorder.observer("fake"));
	for (const hook of HOOKS) {
		const { hook: _h, seq: _s, at: _a, approved: _p, ...fields } = makeEvent(hook as HookName) as unknown as Record<string, unknown>;
		f.bus.raise(hook as HookName, fields as never, { agent: "m1", tool: "t" });
	}
	const { hook: _h, seq: _s, at: _a, approved: _p, ...closeFields } = makeEvent("task.close", { owner: "m1" }) as unknown as Record<string, unknown>;
	f.bus.probe("task.close", closeFields as never);
	takeFakes();
	assert.deepEqual(recorder.entries.map((e) => e.hook), [...HOOKS, "task.close"], "one pair per raise, not one per handler");
	assert.deepEqual(recorder.entries.map((e) => e.probe), [...HOOKS.map(() => false), true]);
	assert.deepEqual(corpusProblems(recorder.entries).filter((p) => !/pairs, fewer than|no pair/.test(p)), []);
	for (const e of recorder.entries) {
		assert.equal(e.scenario, "fake");
		assert.ok(!(OBSERVER_KEY in e.state.rulebook.forum), "observer value removed from the state's rulebook");
		assert.ok(!(OBSERVER_KEY in e.state.effects));
		assert.equal(e.event.hook, e.hook);
	}
});

test("record --keep-valid (lock_kernel.sh): the committed corpus may be kept; a truncated, unparsable or missing file, or one with a pair from an unknown scenario, may not", () => {
	assert.deepEqual(keptProblems(CORPUS_FILE), []);
	const scratch = mkdtempSync(join(tmpdir(), "decorum-corpus-keep-"));
	try {
		const lines = readFileSync(CORPUS_FILE, "utf8").split("\n").filter((l) => l !== "");
		const truncated = join(scratch, "truncated.jsonl");
		writeFileSync(truncated, lines.slice(0, 100).join("\n") + "\n");
		assert.ok(keptProblems(truncated).some((p) => /fewer than|no pair/.test(p)));
		const unknown = join(scratch, "unknown.jsonl");
		writeFileSync(unknown, [...lines, JSON.stringify({ ...JSON.parse(lines[0]!), scenario: "gone" })].join("\n") + "\n");
		assert.ok(keptProblems(unknown).some((p) => p.includes("unknown scenario")));
		const broken = join(scratch, "broken.jsonl");
		writeFileSync(broken, "{not json\n");
		assert.ok(keptProblems(broken).some((p) => p.includes("does not parse")));
		assert.ok(keptProblems(join(scratch, "missing.jsonl"))[0]!.includes("does not exist"));
	} finally {
		rmSync(scratch, { recursive: true, force: true });
	}
});

test("selectEntries: at most MAX per hook, evenly spaced over the recording; once-per-trial hooks keep every occurrence; HOOKS order", () => {
	const fake = (hook: HookName, i: number): CorpusEntry => ({ scenario: `s${i}`, hook, probe: false, event: { hook } as never, state: {} as never });
	const all = [...Array.from({ length: 100 }, (_, i) => fake("tool.call", i)), ...Array.from({ length: 30 }, (_, i) => fake("trial.start", i))];
	const sel = selectEntries(all, 10);
	assert.equal(sel.filter((e) => e.hook === "tool.call").length, 10);
	assert.equal(sel.filter((e) => e.hook === "trial.start").length, 30);
	assert.equal(sel[0]!.hook, "trial.start", "grouped in HOOKS order");
	assert.deepEqual(sel.filter((e) => e.hook === "tool.call").map((e) => e.scenario), ["s0", "s10", "s20", "s30", "s40", "s50", "s60", "s70", "s80", "s90"]);
});

test("observedVersion: v000-base plus the observer rule set to true is a version folder a trial loads (rulebook check)", () => {
	const scratch = mkdtempSync(join(tmpdir(), "decorum-corpus-test-"));
	try {
		const dir = observedVersion(BASE_VERSION, scratch);
		const { rules } = checkVersion(dir);
		assert.ok(rules.includes(OBSERVER_KEY));
		assert.match(readFileSync(join(dir, "rulebook.yaml"), "utf8"), new RegExp(`^  ${OBSERVER_KEY.replace(".", "\\.")}: true$`, "m"));
	} finally {
		rmSync(scratch, { recursive: true, force: true });
	}
});

test("E-8 (needs forum v2): recording from the gate's scripted scenarios meets Q-M6-3", { timeout: 300_000 }, async () => {
	const entries = await recordCorpus();
	assert.deepEqual(corpusProblems(entries), []);
});
