// Q-M4-17, the orderings property (M4 review S-3): seeded random interleavings of close, reopen, mention, `wait`
// and deferred close across four members, on a real ForumRuntime (plan, members, loops, delivery, requests) with
// the real hook bus and base-1's rules (team.max_live = 2; task.close `self` or `manager`, drawn per run) and
// member sessions whose turns end when the test says so. Every interleaving: never more than team.max_live live
// members (checked after every step and as the trial's peak), never a lost delivery (every mention reaches its
// member: a prompt, a steer or a `wait` result), and every held resume eventually fires (after the drain, no member
// has mail left).
//
// The full property is 500 orderings (06 Q-M4-17); the default here is 50 to keep the suite fast
// (DECORUM_ORDERINGS_RUNS=500 runs it in full; 06-test-plan.md, M4 deviations).

import assert from "node:assert/strict";
import { test } from "node:test";
import type { AgentHandle } from "../src/agents.ts";
import { MANAGER } from "../src/constants.ts";
import { inboxOf } from "../src/delivery.ts";
import { liveMembers } from "../src/member_loop.ts";
import type { ManualScheduler } from "../src/scheduler.ts";
import * as A from "../src/tools/actions.ts";
import { trialStartedEvent } from "../src/trace.ts";
import type { ForumRuntime } from "../src/trial.ts";
import { DEFAULT_PORTS } from "../src/trial.ts";
import { addManager, harness, idleHandle, settle } from "./fake-forum.ts";

const RUNS = Number(process.env.DECORUM_ORDERINGS_RUNS ?? 50);
const STEPS = 40;
const MAX_LIVE = 2;
const MEMBERS = ["m1", "m2", "m3", "m4"] as const;

function mulberry32(seed: number): () => number {
	return () => {
		seed = (seed + 0x6d2b79f5) | 0;
		let x = Math.imul(seed ^ (seed >>> 15), 1 | seed);
		x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
		return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
	};
}

/** A member's session as the test drives it: each prompt is a turn that ends when the test calls `end`. */
interface Session {
	received: string[];
	end: (() => void) | null;
	waiting: boolean;
}

function controlledAgent(sessions: Map<string, Session>) {
	return async (rt: ForumRuntime, spec: { name: string; role: string; cwd: string }): Promise<AgentHandle> => {
		const s: Session = { received: [], end: null, waiting: false };
		sessions.set(spec.name, s);
		const h = idleHandle(spec.name, spec.role, spec.cwd);
		const session = h.session as unknown as { prompt: (t: string) => Promise<void>; steer: (t: string) => Promise<void> };
		session.prompt = (text) => {
			s.received.push(text);
			return new Promise<void>((resolve) => {
				s.end = () => {
					s.end = null;
					resolve();
				};
			});
		};
		session.steer = async (text) => {
			s.received.push(text);
		};
		rt.agents.set(spec.name, h);
		return h;
	};
}

const flush = async () => {
	for (let i = 0; i < 4; i++) await new Promise((r) => setImmediate(r));
};

async function oneOrdering(seed: number): Promise<void> {
	const rand = mulberry32(seed);
	const pick = <T>(xs: readonly T[]): T => xs[Math.floor(rand() * xs.length)]!;
	const closeValue = rand() < 0.5 ? "self" : "manager";
	const sessions = new Map<string, Session>();
	const h = await harness({
		forum: { "team.max_live": MAX_LIVE, "task.close": closeValue, "team.min": 0 },
		ports: { makeBus: DEFAULT_PORTS.makeBus, createAgent: controlledAgent(sessions) as never },
	});
	const rt = h.rt;
	const scheduler = rt.scheduler as ManualScheduler;
	addManager(rt);
	rt.trace.emit(trialStartedEvent(rt));
	(rt as unknown as { startForum(): void }).startForum();
	A.submitPlan(rt, MANAGER, { tasks: MEMBERS.flatMap((m) => [1, 2].map((i) => ({ title: `${m} ${i}`, goal: "g", owner: m }))), team: MEMBERS.map((name) => ({ name })) }, "cp");
	await settle(rt);

	const sent: Array<{ token: string; to: string }> = [];
	const where = (what: string) => `seed ${seed} (task.close ${closeValue}), ${what}`;
	const check = (what: string) => assert.ok(liveMembers(rt) <= MAX_LIVE, where(`${what}: ${liveMembers(rt)} live members`));
	const turnOpen = (m: string) => sessions.get(m)?.end != null;
	const memberWait = (m: string) => {
		const s = sessions.get(m)!;
		s.waiting = true;
		void rt.ports.wait(rt, m, 60, undefined).then((out) => {
			s.waiting = false;
			s.received.push(out);
		});
	};
	let n = 0;
	const ops: Array<{ name: string; can: () => string[]; run: (x: string) => void | Promise<void> }> = [
		// close: an owner in its turn closes its task in progress (deferred to the manager under task.close manager)
		{ name: "close", can: () => MEMBERS.filter((m) => turnOpen(m) && rt.plan.currentTaskOf(m)?.state === "in_progress"), run: (m) => void A.closeTask(rt, m, { task: rt.plan.currentTaskOf(m)!.id, summary: "s", evidence: "$ check\nall good, checked by the property test" }) },
		// the manager decides a deferred close
		{ name: "decide", can: () => [...rt.requests.all.values()].filter((r) => r.state === "pending").map((r) => r.id), run: (id) => void A.decide(rt, MANAGER, { request: id, decision: rand() < 0.75 ? "approve" : "reject" }) },
		{ name: "reopen", can: () => [...rt.plan.tasks.values()].filter((t) => t.state === "closed").map((t) => t.id), run: (id) => void A.reopenTask(rt, MANAGER, { task: id, reason: "again" }) },
		// a mention, from the manager or a member in its turn, to any member (spawned or not, live or not)
		{
			name: "mention",
			can: () => [MANAGER, ...MEMBERS.filter(turnOpen)],
			run: (from) => {
				const to = pick(MEMBERS.filter((m) => m !== from));
				const token = `tok-${seed}-${++n}`;
				sent.push({ token, to });
				A.post(rt, from, { thread: "T1", text: `@${to} ${token}` });
			},
		},
		{ name: "wait", can: () => MEMBERS.filter((m) => turnOpen(m) && !sessions.get(m)!.waiting), run: memberWait },
		{ name: "end turn", can: () => MEMBERS.filter((m) => turnOpen(m) && !sessions.get(m)!.waiting), run: (m) => sessions.get(m)!.end!() },
		{ name: "tick", can: () => ["30s"], run: () => scheduler.advance(30_000) },
	];
	for (let step = 0; step < STEPS; step++) {
		const able = ops.map((o) => ({ o, xs: o.can() })).filter((x) => x.xs.length > 0);
		const { o, xs } = pick(able);
		const x = pick(xs);
		try {
			await o.run(x);
		} catch {
			// a tool's refusal is the agent's tool result; the invariants below are what this test checks
		}
		await flush();
		check(`step ${step} (${o.name} ${x})`);
	}
	// drain: every turn ends, every request is approved, time passes, until nothing is left to do
	for (let round = 0; round < 200; round++) {
		const open = MEMBERS.filter((m) => turnOpen(m) && !sessions.get(m)!.waiting);
		for (const m of open) sessions.get(m)!.end!();
		for (const r of [...rt.requests.all.values()].filter((r) => r.state === "pending")) A.decide(rt, MANAGER, { request: r.id, decision: "approve" });
		await flush();
		check(`drain round ${round}`);
		const busy = MEMBERS.some((m) => turnOpen(m) || inboxOf(rt, m).length > 0);
		if (!busy) break;
		await scheduler.advance(30_000);
		await flush();
		check(`drain round ${round} (tick)`);
	}
	assert.ok(rt.stats.peak_live_members <= MAX_LIVE, where(`peak of ${rt.stats.peak_live_members} live members`));
	for (const m of MEMBERS) {
		assert.equal(inboxOf(rt, m).length, 0, where(`${m} still has mail: a held resume never fired (state ${rt.members.get(m)!.state})`));
		assert.ok(!turnOpen(m), where(`${m} is still in a turn after the drain`));
	}
	for (const { token, to } of sent) {
		assert.ok(sessions.get(to)?.received.some((t) => t.includes(token)), where(`${token} for ${to} was never delivered`));
	}
	rt.stop("signal", "end of the property run");
}

test(`Q-M4-17: ${RUNS} seeded random orderings of close, reopen, mention, wait and deferred close across four members keep team.max_live, lose no delivery, and fire every held resume`, { timeout: Math.max(60_000, RUNS * 5_000) }, async () => {
	for (let i = 0; i < RUNS; i++) await oneOrdering(20261201 + i);
});
