// Invariants the runtime holds today that no other test pins (phase 1 W0.4, Q-M0-3). Each was checked to fail when
// the code that holds it is disabled. Time is injected: every trial runs on a ManualScheduler that is never advanced,
// so no timer (wall clock, wait timeout) fires and each outcome follows from the order of forum events alone.

import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { Context } from "@earendil-works/pi-ai";
import type { AgentSession } from "@earendil-works/pi-coding-agent";
import type { ForumRuntime } from "../src/trial.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import { post } from "../src/tools/actions.ts";
import { call, plan, planTask, runTrial, say } from "./helpers.ts";
import "./isolate-git.ts";

/** An agent's pi session, from the runtime's private table: the only way to act in the gaps between pi's events. */
const sessionOf = (runtime: ForumRuntime, name: string): AgentSession =>
	(runtime as unknown as { agents: Map<string, { session: AgentSession }> }).agents.get(name)!.session;

/** The text of every result of `tool` in an agent's context, oldest first. */
const toolResults = (ctx: Context, tool: string): string[] =>
	ctx.messages.flatMap((m) => (m.role === "toolResult" && m.toolName === tool ? [m.content.map((c) => ("text" in c ? c.text : "")).join("\n")] : []));

interface Tokens {
	input: number;
	output: number;
	cacheRead: number;
	cacheWrite: number;
}

/** The usage of each assistant message in a session file, as the provider reported it. */
function sessionUsage(outDir: string, sessionFile: string): Array<Tokens & { cost: { total: number } }> {
	return readFileSync(join(outDir, sessionFile), "utf8")
		.trim()
		.split("\n")
		.map((l) => JSON.parse(l) as { type: string; message?: { role: string; usage?: Tokens & { cost: { total: number } } } })
		.flatMap((e) => (e.type === "message" && e.message?.role === "assistant" && e.message.usage ? [e.message.usage] : []));
}

const PRICES = { input: 3, output: 15, cacheRead: 0.3, cacheWrite: 3.75 };
const priced = (u: Tokens) => (u.input * PRICES.input + u.output * PRICES.output + u.cacheRead * PRICES.cacheRead + u.cacheWrite * PRICES.cacheWrite) / 1e6;
const near = (a: number, b: number, what: string) => assert.ok(Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(b)), `${what}: ${a} != ${b}`);

test("compaction is counted as a model call, with its cost", { timeout: 60_000 }, async () => {
	let ownCalls = 0;
	let summaryCalls = 0;
	const { summary, outDir } = await runTrial(
		{
			single: ({ step, seen }) => {
				// pi's summarisation request for the compaction comes to the same scripted model
				if (seen.includes("<conversation>")) {
					summaryCalls++;
					return say("Summary: the agent wrote a long answer.");
				}
				ownCalls++;
				// an answer this long fills the context past pi's threshold, so pi compacts when the run ends
				return step === 0 ? say(`${"x".repeat(480_000)}`) : say("done");
			},
		},
		{ mode: "single", extra: { scheduler: new ManualScheduler() }, cost: PRICES },
	);
	assert.ok(summaryCalls >= 1, "pi compacted");
	const a = summary.agents[0]!;
	assert.equal(a.usage.compactions, 1);
	assert.equal(a.usage.llmCalls, ownCalls + 1, "the agent's own calls plus one for the compaction");
	assert.equal(summary.llm_calls, ownCalls + 1);
	// the session file holds the agent's own messages; whatever the summary counts beyond them is the compaction's
	const own = sessionUsage(outDir, a.session_file!);
	assert.equal(own.length, ownCalls);
	const sum = (k: keyof Tokens) => own.reduce((s, u) => s + u[k], 0);
	const compaction: Tokens = { input: a.usage.input - sum("input"), output: a.usage.output - sum("output"), cacheRead: a.usage.cacheRead - sum("cacheRead"), cacheWrite: a.usage.cacheWrite - sum("cacheWrite") };
	assert.ok(compaction.input > 0 && compaction.output > 0, `the compaction's tokens are counted: ${JSON.stringify(compaction)}`);
	near(a.usage.costUsd - own.reduce((s, u) => s + priced(u), 0), priced(compaction), "the compaction's cost is counted");
	near(summary.cost_usd, a.usage.costUsd, "the trial's cost");
});


// ---------------------------------------------------------------------------------------------------------
// Forum v2 (base-1) successors of the base-0 forum invariants (W4.22; the base-0 versions were parked by stream C
// in invariants-forum.test.ts.pending): steer reclaim, no lost wake, price-table fallback.
// ---------------------------------------------------------------------------------------------------------

/** Every forum v2 trial here: base-1 with no minimum team, on a fresh scheduler that never advances. */
const V2 = {
	set: { "forum.team.min": 0 } as const,
	get extra() {
		return { scheduler: new ManualScheduler() };
	},
};

/** The schema 2 summary fields these tests read. */
interface Usage2 {
	session_file: string | null;
	usage: { costUsd: number };
}
const v2Agents = (s: unknown): Usage2[] => {
	const x = s as { manager: Usage2; members: Usage2[] };
	return [x.manager, ...x.members];
};

test("steer reclaim (forum v2): a message steered to a busy agent that pi never delivered goes back to its inbox", { timeout: 60_000 }, async () => {
	// (a) A post steered to the manager while it is in a model call, which then calls wait before pi's next steering
	// check: wait takes the post back from pi's queue and returns it at once.
	{
		let inCall!: () => void;
		const managerInCall = new Promise<void>((r) => (inCall = r));
		let steered!: () => void;
		const postSteered = new Promise<void>((r) => (steered = r));
		let firstWait: string | null = null;
		let seenAtEnd = "";
		const { summary } = await runTrial(
			{
				manager: async ({ step, seen, ctx }) => {
					if (step === 0) return call("submit_plan", plan([planTask("m1")], ["m1"]));
					if (step === 1) {
						// hold this model call open until m1's post has been routed to the manager, which is busy
						inCall();
						await postSteered;
						return call("wait", { timeout_sec: 30 });
					}
					firstWait ??= toolResults(ctx, "wait")[0] ?? "";
					if (!seen.includes("[K1] closed by m1")) return call("wait", { timeout_sec: 30 });
					seenAtEnd = seen;
					return say("done");
				},
				m1: async ({ seen, made }) => {
					if (!seen.includes("[brief] Task K1")) return say("no task yet");
					if (!(made ?? []).some((c) => c.tool === "post")) {
						await managerInCall;
						return call("post", { thread: "T1", text: "@manager hello from m1" });
					}
					if (!(made ?? []).some((c) => c.tool === "close_task")) return call("close_task", { task: "K1", summary: "posted", evidence: "$ echo posted\nposted" });
					return say("ok");
				},
			},
			{
				...V2,
				// post() emits the event (this subscriber) and then routes it, steering it into the busy manager, in
				// the same synchronous call; the held model call resumes only after that
				onRuntime: (rt) => rt.trace.subscribe((ev) => ev.kind === "post" && (ev as { post: { author: string } }).post.author === "m1" && steered()),
			},
		);
		assert.equal((summary as unknown as { end_reason: string }).end_reason, "manager_done");
		assert.match(firstWait ?? "", /m1: @manager hello from m1/, `the first wait returns the steered post: ${firstWait}`);
		assert.equal(seenAtEnd.match(/hello from m1/g)?.length, 1, "the manager gets the post once, not again from pi's queue");
	}

	// (b) A post steered to a member after pi's last steering check of its run (pi is settling): the kernel takes it
	// back when the run ends, so the member is prompted with it instead of idling with it unread (with
	// member.idle_turns 1 an unread post would leave the task stalled).
	{
		let runtime!: ForumRuntime;
		let injected = false;
		const { summary, repo } = await runTrial(
			{
				manager: ({ step, seen }) => {
					if (step === 0) return call("submit_plan", plan([planTask("m1")], ["m1"]));
					if (!/\[K1\] (closed by|m1 stopped without closing)/.test(seen)) return call("wait", { timeout_sec: 30 });
					return say("done");
				},
				m1: ({ step, seen, made }) => {
					if (step === 0) {
						sessionOf(runtime, "m1").subscribe((ev) => {
							if (ev.type !== "agent_settled" || injected) return;
							injected = true;
							post(runtime, "manager", { thread: "T1", text: "@m1 also write c.txt" });
						});
						return say("Thinking.");
					}
					assert.match(seen, /manager: @m1 also write c\.txt/);
					if (!(made ?? []).some((c) => c.tool === "write")) return call("write", { path: "c.txt", content: "c\n" });
					if (!(made ?? []).some((c) => c.tool === "close_task")) return call("close_task", { task: "K1", summary: "wrote c.txt", evidence: "$ cat c.txt\nc" });
					return say("ok");
				},
			},
			{ ...V2, set: { ...V2.set, "forum.member.idle_turns": 1 }, onRuntime: (rt) => (runtime = rt) },
		);
		assert.ok(injected, "the post was made while m1's run was settling");
		assert.equal((summary as unknown as { end_reason: string }).end_reason, "manager_done");
		assert.equal(runtime.plan.task("K1").state, "closed", "m1 read the post and did the work");
		assert.ok(existsSync(join(repo, "c.txt")));
	}
});

test("no lost wake (forum v2): a post that reaches a member as its turn ends, after its close_task, wakes it", { timeout: 60_000 }, async () => {
	let runtime!: ForumRuntime;
	let injected = false;
	let managerWaits = 0;
	const { summary, repo } = await runTrial(
		{
			manager: ({ step, seen }) => {
				if (step === 0) return call("submit_plan", plan([planTask("m1")], ["m1"]));
				// with no task in progress the manager's wait returns at once; a member never woken never posts
				if (!seen.includes("m1: @manager wrote b.txt") && ++managerWaits < 200) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			m1: ({ seen, made }) => {
				if (!(made ?? []).some((c) => c.tool === "close_task")) return call("close_task", { task: "K1", summary: "first", evidence: "$ true\nok" });
				if (!seen.includes("manager: @m1 one more: write b.txt")) return say("ok");
				if (!(made ?? []).some((c) => c.tool === "write")) return call("write", { path: "b.txt", content: "b\n" });
				if (!(made ?? []).some((c) => c.tool === "post")) return call("post", { thread: "T1", text: "@manager wrote b.txt" });
				return say("ok");
			},
		},
		{
			...V2,
			onRuntime: (rt) => {
				runtime = rt;
				// m1's session: the manager's post lands the moment m1's run ends (its task already closed), before the
				// member loop decides whether m1 is idle
				const create = rt.ports.createAgent;
				(rt.ports as { createAgent: typeof create }).createAgent = async (r, spec) => {
					const h = await create(r, spec);
					if (spec.name !== "m1") return h;
					const prompt = h.session.prompt.bind(h.session);
					(h.session as { prompt: typeof prompt }).prompt = async (...args: Parameters<typeof prompt>) => {
						const out = await prompt(...args);
						if (!injected && runtime.plan.task("K1").state === "closed") {
							injected = true;
							post(runtime, "manager", { thread: "T1", text: "@m1 one more: write b.txt" });
						}
						return out;
					};
					return h;
				};
			},
		},
	);
	assert.ok(injected, "the post was made as m1's run ended, after its close_task");
	assert.equal((summary as unknown as { end_reason: string }).end_reason, "manager_done");
	assert.ok(existsSync(join(repo, "b.txt")), "m1 was woken by the post and did the work");
	assert.ok(managerWaits < 200, "the manager heard back from m1");
});

test("no lost wake (forum v2): the manager's wait returns when the last member goes idle while it waits", { timeout: 60_000 }, async () => {
	let secondWait!: () => void;
	const managerInSecondWait = new Promise<void>((r) => (secondWait = r));
	let waits = 0;
	let released = "";
	const { summary } = await runTrial(
		{
			manager: ({ step, seen, ctx }) => {
				if (step === 0) return call("submit_plan", plan([planTask("m1")], ["m1"]));
				const results = toolResults(ctx, "wait");
				if (results.some((r) => r.startsWith("No member has a task in progress"))) {
					released = results.find((r) => r.startsWith("No member has a task in progress"))!;
					return say("done");
				}
				if (seen.includes("[K1] closed by m1") && ++waits === 1) setTimeout(secondWait, 20);
				return call("wait", { timeout_sec: 600 });
			},
			m1: async ({ made }) => {
				if (!(made ?? []).some((c) => c.tool === "close_task")) return call("close_task", { task: "K1", summary: "done", evidence: "$ true\nok" });
				// end the turn (and go idle) only once the manager is inside its wait after the close
				await managerInSecondWait;
				await new Promise((r) => setTimeout(r, 20));
				return say("ok");
			},
		},
		{ ...V2 },
	);
	assert.equal((summary as unknown as { end_reason: string }).end_reason, "manager_done");
	assert.match(released, /No member has a task in progress/, "the scheduler never advances: only the release could end that wait");
});

test("price-table fallback (forum v2): a provider that reports tokens but no cost is priced from the model's table", { timeout: 60_000 }, async () => {
	const { summary, outDir } = await runTrial(
		{
			manager: ({ step, seen }) => {
				if (step === 0) return call("submit_plan", plan([planTask("m1")], ["m1"]));
				if (!seen.includes("[K1] closed by m1")) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			m1: ({ step }) =>
				step === 0 ? call("write", { path: "a.txt", content: "a\n" }) : step === 1 ? call("close_task", { task: "K1", summary: "wrote a.txt", evidence: "$ cat a.txt\na" }) : say("ok"),
		},
		{ ...V2, cost: PRICES },
	);
	let total = 0;
	const agents = v2Agents(summary);
	assert.equal(agents.length, 2, "the manager and m1");
	for (const a of agents) {
		const usage = sessionUsage(outDir, a.session_file!);
		assert.ok(usage.length > 0);
		for (const u of usage) {
			assert.equal(u.cost.total, 0, "the provider reports no cost");
			assert.ok(u.input + u.output > 0, "but does report tokens");
		}
		const expected = usage.reduce((s, u) => s + priced(u), 0);
		assert.ok(expected > 0);
		assert.ok(usage.some((u) => u.cacheRead > 0) && usage.some((u) => u.cacheWrite > 0), "every price in the table is used");
		near(a.usage.costUsd, expected, `${a.session_file}: the cost from the price table`);
		total += expected;
	}
	near((summary as unknown as { cost_usd: number }).cost_usd, total, "the trial's cost");
});
