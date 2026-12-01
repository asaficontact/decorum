// Runtime-level behaviour tests for rule values that runtime.test.ts does not exercise (phase 1 W1.9, Q-M1-8).
// Each base-0 rule needs at least one scripted forum trial that fails when the rule's handlers are replaced by
// allow-only handlers (the mutation test, test/mutation.test.ts). runtime.test.ts already covers:
//
//   visibility: participants        "visibility: participants keeps a worker out of other threads"
//   closing: evidence               "closing: evidence refuses a finish without evidence"
//   authority: manager / player     "under authority: manager the authority's write and edit are refused, ..."
//                                   "under authority: player, and in single mode, the authority edits files itself"
//   budget.max_live_workers (spawn) "assigning past max_live_workers is refused, logged, and shown to the authority"
//                                   "two assign_workers calls in one message respect the live cap and never reuse a name"
//   budget.max_workers_total        "base-0 starts at most 6 workers in a trial"
//   budget.min_workers_total        "base-0's minimum team: ..."; "an authority that never builds the team is stopped ..."
//
// Missing until now, added here: `posting: participants` (no test at all, so a no-op posting rule survived), and
// the resume half of `budget.max_live_workers` (the `member.resume` probe; only the spawn half was tested).
// Test names start with "rules behaviour:" so the mutation test can select them by name pattern.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { ForumEvent } from "../src/forum.ts";
import { call, runTrial, say } from "./helpers.ts";

const events = (outDir: string): ForumEvent[] =>
	readFileSync(join(outDir, "forum.jsonl"), "utf8")
		.trim()
		.split("\n")
		.map((l) => JSON.parse(l) as ForumEvent);

// Today's exact texts (enforce.ts checkPost; tools/shared.ts refuse). Rule files must keep them byte-identical.
const POSTING_REASON = "Under this rulebook you may post only in threads you participate in.";
const POSTING_ERROR = `Refused by the rulebook (posting): ${POSTING_REASON}`;

test("rules behaviour: posting: participants refuses a non-participant's post with today's text, and a participant's post goes through", async () => {
	const { summary, outDir } = await runTrial(
		{
			authority: ({ step, seen }) => {
				if (step === 0) return call("open_thread", { title: "private", goal: "g" });
				if (step === 1) return call("open_thread", { title: "work", goal: "g" });
				if (step === 2) return call("assign_workers", { thread: "T2", workers: [{ name: "w1", persona: "p", instructions: "i" }] });
				if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			w1: ({ step, seen }) => {
				if (step === 0) return call("post", { thread: "T1", text: "let me in" });
				if (step === 1) {
					assert.ok(seen.includes(POSTING_ERROR), "the non-participant sees today's exact refusal");
					return call("post", { thread: "T2", text: "progress in my own thread" });
				}
				if (step === 2) return call("finish", { summary: "posted in T2 only" });
				return say("ok");
			},
		},
		{ rulebook: { posting: "participants" } },
	);
	assert.equal(summary.end_reason, "authority_done");
	assert.deepEqual(summary.refusals.map((r) => [r.agent, r.tool, r.rule, r.reason]), [["w1", "post", "posting", POSTING_REASON]]);
	const evs = events(outDir);
	const refusals = evs.flatMap((e) => (e.kind === "refusal" ? [[e.agent, e.tool, e.rule, e.reason]] : []));
	assert.deepEqual(refusals, [["w1", "post", "posting", POSTING_REASON]]);
	const posts = evs.flatMap((e) => (e.kind === "post" ? [[e.post.thread, e.post.author, e.post.text]] : []));
	assert.deepEqual(posts, [["T2", "w1", "progress in my own thread"]], "the refused post was never made; the participant's was");
	assert.equal(summary.agents.find((a) => a.name === "w1")?.assignment?.status, "finished");
});

test("rules behaviour: under the live cap a finished worker with a new post resumes only when a slot frees", async () => {
	const { summary, outDir } = await runTrial(
		{
			authority: ({ step, seen }) => {
				if (step === 0) return call("open_thread", { title: "a", goal: "g" });
				if (step === 1) return call("open_thread", { title: "b", goal: "g" });
				if (step === 2) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "write a" }] });
				if (!seen.includes("w1 finished its assignment: a")) return call("wait", { timeout_sec: 30 });
				if (!seen.includes("Started w2")) return call("assign_workers", { thread: "T2", workers: [{ name: "w2", persona: "p", instructions: "wait for go" }] });
				// w2 is working (blocked in wait), so the one slot is taken: this post must not resume w1 yet.
				if (!/Posted \S+ in T1\./.test(seen)) return call("post", { thread: "T1", text: "now write b" });
				if (!/Posted \S+ in T2\./.test(seen)) return call("post", { thread: "T2", text: "go" });
				if (!seen.includes("w1 finished its assignment: b")) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			w1: ({ step }) => {
				if (step === 0) return call("finish", { summary: "a" });
				if (step === 1) return say("ok");
				if (step === 2) return call("finish", { summary: "b" });
				return say("ok");
			},
			w2: ({ step, seen }) => {
				if (step === 0) return call("wait", { timeout_sec: 30 });
				if (!seen.includes("[T2] authority: go")) return call("wait", { timeout_sec: 30 });
				if (!seen.includes("Finished;")) return call("finish", { summary: "went" });
				return say("ok");
			},
		},
		{ rulebook: { budget: { max_live_workers: 1 } } },
	);
	assert.equal(summary.end_reason, "authority_done");
	const evs = events(outDir);
	const notes = evs.flatMap((e) => (e.kind === "note" ? [e.text] : []));
	assert.ok(
		notes.includes("w1 has new messages and will resume when a slot frees: At most 1 workers may work at once; 1 are working."),
		`the resume was held back with today's note; notes: ${JSON.stringify(notes)}`,
	);
	// w1's second assignment starts only after w2 finished: the cap of 1 held throughout.
	const finished = evs.flatMap((e) => (e.kind === "finished" ? [e.assignment.worker + ":" + e.assignment.summary] : []));
	assert.deepEqual(finished, ["w1:a", "w2:went", "w1:b"]);
	assert.equal(summary.refusals.length, 0, "a held-back resume is a note, not a refusal row");
});
