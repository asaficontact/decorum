// The injectable scheduler (phase 1 W0.3): the real one passes through to Node, and the manual one tests rely on
// fires timers in due order, with ties in set order, nested timers, clears, and promise continuations settled between
// firings as with Node's timers; and the runtime's wait timeout and wall clock really run on it.

import assert from "node:assert/strict";
import { test } from "node:test";
import { ManualScheduler, realScheduler } from "../src/scheduler.ts";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Turn } from "./helpers.ts";
import { call, plan, planTask, runTrial } from "./helpers.ts";
import "./isolate-git.ts";

test("the real scheduler is Node's clock and timers", async () => {
	const before = Date.now();
	assert.ok(realScheduler.now() >= before && realScheduler.now() <= Date.now());
	let fired = false;
	await new Promise<void>((resolve) => realScheduler.setTimeout(() => ((fired = true), resolve()), 1));
	assert.ok(fired);
	let cleared = true;
	const h = realScheduler.setTimeout(() => (cleared = false), 1);
	realScheduler.clearTimeout(h);
	await new Promise((r) => setTimeout(r, 10));
	assert.ok(cleared, "a cleared timer does not fire");
});

test("the manual clock moves only when advanced, and fires timers in due order with ties in set order", async () => {
	const s = new ManualScheduler(1000);
	const log: string[] = [];
	s.setTimeout(() => log.push(`c@${s.now()}`), 30);
	s.setTimeout(() => log.push(`a@${s.now()}`), 10);
	s.setTimeout(() => log.push(`b1@${s.now()}`), 20);
	s.setTimeout(() => log.push(`b2@${s.now()}`), 20);
	s.setTimeout(() => log.push(`late@${s.now()}`), 100);
	assert.equal(s.now(), 1000);
	assert.equal(s.pending, 5);
	await s.advance(50);
	assert.deepEqual(log, ["a@1010", "b1@1020", "b2@1020", "c@1030"]);
	assert.equal(s.now(), 1050, "the clock ends at the end of the advance");
	assert.equal(s.pending, 1);
	await s.advance(50);
	assert.deepEqual(log.at(-1), "late@1100");
	assert.equal(s.pending, 0);
});

test("a timer set by a firing timer fires in the same advance when it falls due within it", async () => {
	const s = new ManualScheduler(0);
	const log: number[] = [];
	s.setTimeout(() => {
		log.push(s.now());
		s.setTimeout(() => log.push(s.now()), 5);
		s.setTimeout(() => log.push(s.now()), 500);
	}, 10);
	await s.advance(20);
	assert.deepEqual(log, [10, 15]);
	assert.equal(s.pending, 1);
});

test("a cleared timer never fires, and a zero or negative delay is due now", async () => {
	const s = new ManualScheduler(0);
	let fired = 0;
	const h = s.setTimeout(() => fired++, 10);
	s.clearTimeout(h);
	s.setTimeout(() => fired++, 0);
	s.setTimeout(() => fired++, -5);
	await s.advance(0);
	assert.equal(fired, 2);
	assert.equal(s.pending, 0);
});

test("a promise continuation of one timer runs before the next timer fires, as with Node's timers", async () => {
	const s = new ManualScheduler(0);
	let bFired = false;
	let b: unknown;
	s.setTimeout(() => {
		void Promise.resolve().then(() => s.clearTimeout(b));
	}, 10);
	b = s.setTimeout(() => (bFired = true), 20);
	await s.advance(30);
	assert.equal(bFired, false, "timer B was cleared by A's continuation before it fell due");
});

test("a throwing timer stops the advance at its due time; a further advance fires the rest", async () => {
	const s = new ManualScheduler(0);
	const log: number[] = [];
	s.setTimeout(() => {
		throw new Error("boom");
	}, 10);
	s.setTimeout(() => log.push(s.now()), 20);
	await assert.rejects(s.advance(30), /boom/);
	assert.equal(s.now(), 10);
	assert.deepEqual(log, []);
	await s.advance(20);
	assert.deepEqual(log, [20]);
	assert.equal(s.now(), 30);
});

test("the runtime's wait timeout and wall clock run on the injected scheduler (forum v2, base-1)", async () => {
	const s = new ManualScheduler();
	const timeouts: Record<string, number> = { manager: 0, m1: 0 };
	// Both agents wait forever: the manager for m1, m1 for a message. Only simulated time can end the trial.
	const waiter =
		(who: string) =>
		({ ctx }: Turn) => {
			const last = ctx.messages.at(-1);
			if (last?.role === "toolResult" && last.toolName === "wait" && last.content.some((c) => "text" in c && c.text.startsWith("No forum message in 30 s.")))
				timeouts[who]!++;
			return call("wait", { timeout_sec: 30 });
		};
	const trial = runTrial(
		{
			manager: (t) => (t.step === 0 ? call("submit_plan", plan([planTask("m1")], ["m1"])) : waiter("manager")(t)),
			m1: waiter("m1"),
		},
		{ set: { "forum.team.min": 0, "limits.wall_clock_sec": 100, "limits.usd_per_trial": null }, extra: { scheduler: s } },
	);
	let done = false;
	void trial.finally(() => (done = true));
	const t0 = Date.now();
	// Each step: let both agents block (the wall clock and two wait timers pending), then move 10 simulated seconds.
	for (let i = 0; i < 50 && !done; i++) {
		for (let k = 0; k < 200 && s.pending < 3 && !done; k++) await new Promise((r) => setTimeout(r, 5));
		await s.advance(10_000);
	}
	const { summary, outDir } = await trial;
	const s2 = summary as unknown as { end_reason: string };
	assert.equal(s2.end_reason, "limits.wall_clock_sec", "the simulated wall clock of 100 s ended the trial");
	// the wall-clock timer stopped it at exactly 100 simulated seconds, not the limit check at a later tool call
	// (the next wait timeouts fall at about 120 s)
	const at100 = new Date(Date.UTC(2026, 0, 1) + 100_000).toISOString();
	const events = readFileSync(join(outDir, "forum.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l)) as Array<{ kind: string; at: string; limit?: string; reason?: string }>;
	const stops = events.filter((e) => e.kind === "limit_stop");
	assert.ok(
		stops.length === 1 && stops[0]!.limit === "limits.wall_clock_sec" && stops[0]!.at === at100 && stops[0]!.reason!.includes("run 100 s of its 100 s"),
		`the wall-clock timer stopped the trial: ${JSON.stringify(stops)}`,
	);
	// waits started near 0 s time out at about 30, 60 and 90 s; the clock stops the trial at 100 s
	assert.ok(timeouts.manager! >= 2 && timeouts.m1! >= 2, `waits timed out on the simulated clock: ${JSON.stringify(timeouts)}`);
	assert.ok(Date.now() - t0 < 15_000, "no real 30 s or 100 s timer was waited for");
	assert.equal(s.pending, 0, "the trial leaves no timer behind");
});
