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

