// Invariants the runtime holds today that no other test pins (phase 1 W0.4, Q-M0-3). Each was checked to fail when
// the code that holds it is disabled. Time is injected: every trial runs on a ManualScheduler that is never advanced,
// so no timer (wall clock, wait timeout) fires and each outcome follows from the order of forum events alone.

import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { Context } from "@earendil-works/pi-ai";
import type { AgentSession } from "@earendil-works/pi-coding-agent";
import type { ForumRuntime } from "../src/runtime.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import { call, runTrial, say } from "./helpers.ts";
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

test("steer reclaim: a message steered to a busy agent that pi never delivered goes back to its inbox", { timeout: 60_000 }, async () => {
	// (a) A post steered to the authority while it is in a model call, which then calls wait before pi's next
	// steering check: wait takes the post back from pi's queue and returns it at once.
	{
		let inCall!: () => void;
		const authorityInCall = new Promise<void>((r) => (inCall = r));
		let steered!: () => void;
		const postSteered = new Promise<void>((r) => (steered = r));
		let firstWait: string | null = null;
		let seenAtEnd = "";
		const { summary } = await runTrial(
			{
				authority: async ({ step, seen, ctx }) => {
					if (step === 0) return call("open_thread", { title: "t", goal: "g" });
					if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "post, then finish" }] });
					if (step === 2) {
						// hold this model call open until w1's post has been routed to the authority, which is busy
						inCall();
						await postSteered;
						return call("wait", { timeout_sec: 30 });
					}
					firstWait ??= toolResults(ctx, "wait")[0] ?? "";
					if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
					seenAtEnd = seen;
					return say("done");
				},
				w1: async ({ step }) => {
					if (step === 0) {
						await authorityInCall;
						return call("post", { thread: "T1", text: "hello from w1" });
					}
					if (step === 1) return call("finish", { summary: "posted" });
					return say("ok");
				},
			},
			{
				extra: { scheduler: new ManualScheduler() },
				// the runtime's own subscriber routes (and steers) the post before this one runs
				onRuntime: (rt) => rt.forum.subscribe((ev) => ev.kind === "post" && ev.post.author === "w1" && steered()),
			},
		);
		assert.equal(summary.end_reason, "authority_done");
		assert.match(firstWait ?? "", /w1: hello from w1/, `the first wait returns the steered post: ${firstWait}`);
		assert.equal(seenAtEnd.match(/hello from w1/g)?.length, 1, "the authority gets the post once, not again from pi's queue");
	}

	// (b) A post steered to a worker after pi's last steering check of its run (pi is settling): the runtime takes it
	// back when the run ends, so the worker is prompted with it instead of being marked stopped with it unread.
	{
		let runtime!: ForumRuntime;
		let injected = false;
		const { summary } = await runTrial(
			{
				authority: ({ step, seen }) => {
					if (step === 0) return call("open_thread", { title: "t", goal: "g" });
					if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "think" }] });
					if (!/w1 (finished|stopped)/.test(seen)) return call("wait", { timeout_sec: 30 });
					return say("done");
				},
				w1: ({ step, seen }) => {
					if (step === 0) {
						sessionOf(runtime, "w1").subscribe((ev) => {
							if (ev.type !== "agent_settled" || injected) return;
							injected = true;
							runtime.forum.post("T1", "authority", "w1, also write c.txt");
						});
						return say("Thinking.");
					}
					if (step === 1) {
						assert.match(seen, /authority: w1, also write c\.txt/);
						return call("write", { path: "c.txt", content: "c\n" });
					}
					if (step === 2) return call("finish", { summary: "wrote c.txt" });
					return say("ok");
				},
			},
			{ extra: { scheduler: new ManualScheduler(), maxWorkerNudges: 0 }, onRuntime: (rt) => (runtime = rt) },
		);
		assert.ok(injected, "the post was made while w1's run was settling");
		const w1 = summary.agents.find((a) => a.name === "w1")!;
		assert.deepEqual([w1.assignment?.status, w1.assignment?.summary], ["finished", "wrote c.txt"], "w1 read the post and did the work");
	}
});

test("no lost wake: a post that reaches a worker between finish() and the end of its loop wakes it", { timeout: 60_000 }, async () => {
	let runtime!: ForumRuntime;
	let injected = false;
	const { summary, repo } = await runTrial(
		{
			authority: ({ step, seen }) => {
				if (step === 0) return call("open_thread", { title: "t", goal: "g" });
				if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "finish" }] });
				// a worker that is never woken leaves no worker working, and wait says so
				if (!seen.includes("w1 finished its assignment: second") && !seen.includes("No worker is working")) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			w1: ({ step, seen }) => {
				if (step === 0) {
					// After pi settles, the run's end empties pi's queue (queue_update): w1 has finished, is no longer
					// running, and its loop has not ended yet. The authority's post lands exactly there.
					let settled = false;
					sessionOf(runtime, "w1").subscribe((ev) => {
						if (ev.type === "agent_settled") settled = true;
						else if (ev.type === "queue_update" && settled && !injected && runtime.forum.assignmentOf("w1")?.status === "finished") {
							injected = true;
							runtime.forum.post("T1", "authority", "@w1 one more: write b.txt");
						}
					});
					return call("finish", { summary: "first" });
				}
				if (step === 1) return say("ok");
				if (step === 2) {
					assert.match(seen, /authority: @w1 one more: write b\.txt/);
					return call("write", { path: "b.txt", content: "b\n" });
				}
				if (step === 3) return call("finish", { summary: "second" });
				return say("ok");
			},
		},
		{ extra: { scheduler: new ManualScheduler() }, onRuntime: (rt) => (runtime = rt) },
	);
	assert.ok(injected, "the post was made between w1's finish() and the end of its loop");
	const w1 = summary.agents.find((a) => a.name === "w1")!;
	assert.deepEqual([w1.assignment?.status, w1.assignment?.summary], ["finished", "second"], "w1 was woken by the post and did the work");
	assert.ok(existsSync(join(repo, "b.txt")));
});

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

test("price-table fallback: a provider that reports tokens but no cost is priced from the model's table", { timeout: 60_000 }, async () => {
	const { summary, outDir } = await runTrial(
		{
			authority: ({ step, seen }) => {
				if (step === 0) return call("open_thread", { title: "t", goal: "g" });
				if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "write a.txt" }] });
				if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			w1: ({ step }) => (step === 0 ? call("write", { path: "a.txt", content: "a\n" }) : step === 1 ? call("finish", { summary: "wrote a.txt" }) : say("ok")),
		},
		{ extra: { scheduler: new ManualScheduler() }, cost: PRICES },
	);
	let total = 0;
	for (const a of summary.agents) {
		const usage = sessionUsage(outDir, a.session_file!);
		assert.ok(usage.length > 0);
		for (const u of usage) {
			assert.equal(u.cost.total, 0, "the provider reports no cost");
			assert.ok(u.input + u.output > 0, "but does report tokens");
		}
		const expected = usage.reduce((s, u) => s + priced(u), 0);
		assert.ok(expected > 0);
		assert.ok(usage.some((u) => u.cacheRead > 0) && usage.some((u) => u.cacheWrite > 0), "every price in the table is used");
		near(a.usage.costUsd, expected, `${a.name}'s cost from the price table`);
		total += expected;
	}
	near(summary.cost_usd, total, "the trial's cost");
});
