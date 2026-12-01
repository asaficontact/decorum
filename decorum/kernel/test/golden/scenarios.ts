// The golden scenarios: `--faux smoke` in each of the four modes, and the deterministic scripted scenarios of
// runtime.test.ts and evomas.test.ts (same policies, minus the assertions those tests make inside them). Every
// scripted agent here decides from what it has been sent (its step and the text in its context), never from timing.
//
// Not goldens, because their outcome depends on a real timer or on the environment (they keep asserting only their
// end reason in their own test files):
//   runtime.test.ts  "the dollar budget stops every agent ..."             spend = faux token estimates of the context,
//                                                                         which hold machine-specific absolute paths
//                    "the wall clock stops a trial whose agent is stuck"  wall clock
//                    "a post reaches a busy authority ... (steering)"     the authority polls with `sleep 0.2` until
//                                                                         the post arrives: its calls depend on timing
//                    "a stop while a worker has a queued message ..."     wall clock
//                    "an @name reaches that agent from any thread ..."    w1's wait(1) is clamped to 10 s and runs out
//                    "a benchmark clock tighter than the rulebook's ..."  wall clock
//   evomas.test.ts   "workers that spend their share of the budget ..."   spend, as above
//                    "peer review: a reader layer that spends its share"  spend, as above
//                    "an answer whose patch does not apply, twice, ..."   the outcome text (summary, kernel note, the
//                    "an aggregator whose patch does not apply is asked   retry prompt) holds the host's git and
//                     once more ... and its corrected patch applies"      patch(1) messages, which differ by platform
//                                                                         and version; a pinned golden must not
// Adapted so that no decision depends on timing:
//   "at most max_live_workers workers work at once" (evomas.test.ts) sleeps 150 ms inside its policy; its golden,
//   vote-live-cap, is the same trial without the sleep.
//   "base-0 starts at most 6 workers in a trial" (runtime.test.ts) waits once and then assigns, so whether the live
//   cap or the total cap refuses depends on timing; its golden, forum-six-worker-cap, waits until the first four
//   workers have finished and raises the live cap to 8, so only the total cap refuses.

import { fauxAssistantMessage, fauxToolCall } from "@earendil-works/pi-ai";
import type { Mode } from "../../src/runtime.ts";
import type { Turn } from "../helpers.ts";
import { call, say } from "../helpers.ts";
import type { Capture, Jitter } from "./harness.ts";
import { runScripted, runSmoke } from "./harness.ts";

export interface Scenario {
	name: string;
	/** The golden file it is recorded in: one per mode. */
	group: Mode;
	run: (jitter: Jitter) => Promise<Capture>;
}

/** The golden files, one per mode; the comparison modes' files are pinned (PINNED). */
export const GROUPS: readonly Mode[] = ["forum", "single", "vote", "peer-review"];

const worker = (file: string) => ({ step }: Turn) => {
	if (step === 0) return call("write", { path: file, content: `${file}\n` });
	if (step === 1) return call("post", { thread: "T1", text: `wrote ${file}` });
	if (step === 2) return call("finish", { summary: `wrote ${file}` });
	return say("ok");
};

/** A vote worker that writes its own file (or edits a shared one) and leaves it uncommitted. */
const writer = (file: string, content = `${file}\n`) => ({ step }: Turn) => (step === 0 ? call("write", { path: file, content }) : say(`wrote ${file}`));

const promptOf = (t: Turn) => {
	const c = t.ctx.messages[0]!.content;
	return typeof c === "string" ? c : c.map((x) => ("text" in x ? x.text : "")).join("");
};

const reportOf = (prompt: string, w: string) => new RegExp(`--- ${w} ---\\n([\\s\\S]*?)(?:\\n--- [a-z]+\\d+ ---|$)`).exec(prompt)?.[1]?.trim() ?? "";
const blocks = (prompt: string) => [...prompt.matchAll(/^--- ([a-z]+\d+) ---$/gm)].map((m) => m[1]);

const many = (n: number) => Array.from({ length: n }, () => ({ persona: "p", instructions: "i" }));
const finishAtOnce = ({ step }: Turn) => (step === 0 ? call("finish", { summary: "ok" }) : say("ok"));

export const SCENARIOS: Scenario[] = [
	// ---------- --faux smoke, as the CLI runs it (cli.test.ts's flags) ----------
	{ name: "smoke-forum", group: "forum", run: (jitter) => runSmoke({ mode: "forum", jitter }) },
	{ name: "smoke-single", group: "single", run: (jitter) => runSmoke({ mode: "single", jitter }) },
	{ name: "smoke-vote", group: "vote", run: (jitter) => runSmoke({ mode: "vote", workers: 3, instanceId: "smoke__smoke-1", commitPolicy: "leave", jitter }) },
	{ name: "smoke-peer-review", group: "peer-review", run: (jitter) => runSmoke({ mode: "peer-review", workers: 2, commitPolicy: "leave", jitter }) },

	// ---------- runtime.test.ts ----------
	{
		name: "forum-two-workers",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "Two files", goal: "a.txt and b.txt exist" });
						if (step === 1)
							return call("assign_workers", {
								thread: "T1",
								workers: [
									{ name: "alice", persona: "You write a.txt.", instructions: "Write a.txt then finish." },
									{ persona: "You write b.txt.", instructions: "Write b.txt then finish." },
								],
							});
						if (!(seen.includes("alice finished") && seen.includes("w2 finished"))) return call("wait", { timeout_sec: 30 });
						return say("All done.");
					},
					alice: worker("a.txt"),
					w2: worker("b.txt"),
				},
				{ jitter },
			),
	},
	{
		name: "single-write",
		group: "single",
		run: (jitter) => runScripted({ single: ({ step }) => (step === 0 ? call("write", { path: "s.txt", content: "s\n" }) : say("done")) }, { mode: "single", jitter }),
	},
	{
		name: "forum-live-cap-refusal",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: many(2) });
						return say("understood");
					},
				},
				{ rulebook: { budget: { max_live_workers: 1 } }, jitter },
			),
	},
	{
		name: "forum-sent-back",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "write v1" }] });
						if (!seen.includes("w1 finished its assignment: v1")) return call("wait", { timeout_sec: 30 });
						if (!seen.includes("Posted")) return call("post", { thread: "T1", text: "Also write v2.txt." });
						if (!seen.includes("w1 finished its assignment: v2")) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					w1: ({ step }) => {
						if (step === 0) return call("write", { path: "v1.txt", content: "1\n" });
						if (step === 1) return call("finish", { summary: "v1" });
						if (step === 2) return say("ok");
						if (step === 3) return call("write", { path: "v2.txt", content: "2\n" });
						if (step === 4) return call("finish", { summary: "v2" });
						return say("ok");
					},
				},
				{ jitter },
			),
	},
	{
		name: "forum-nudged-then-stopped",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "i" }] });
						if (!seen.includes("w1 stopped without finishing")) return call("wait", { timeout_sec: 30 });
						return say("noted");
					},
					w1: () => say("I am thinking about it."),
				},
				{ jitter },
			),
	},
	{
		name: "forum-isolated-merge",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "write iso.txt" }] });
						if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
						if (!seen.includes("Merged decorum/w1")) return call("merge_worker", { worker: "w1" });
						return say("merged");
					},
					w1: ({ step }) => {
						if (step === 0) return call("write", { path: "iso.txt", content: "iso\n" });
						if (step === 1) return call("finish", { summary: "wrote iso.txt" });
						return say("ok");
					},
				},
				{ rulebook: { workspace: "isolated" }, jitter },
			),
	},
	{
		name: "forum-visibility-refusal",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "private", goal: "g" });
						if (step === 1) return call("open_thread", { title: "work", goal: "g" });
						if (step === 2) return call("assign_workers", { thread: "T2", workers: [{ name: "w1", persona: "p", instructions: "i" }] });
						if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					w1: ({ step }) => {
						if (step === 0) return call("read_thread", { thread: "T1" });
						if (step === 1) return call("finish", { summary: "could not read T1" });
						return say("ok");
					},
				},
				{ rulebook: { visibility: "participants" }, jitter },
			),
	},
	{
		name: "forum-closing-evidence",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "i" }] });
						if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					w1: ({ step }) => {
						if (step === 0) return call("finish", { summary: "done", evidence: "trust me" });
						if (step === 1) return call("finish", { summary: "done", evidence: "ran: pytest -q -> 14 passed in 1.2s" });
						return say("ok");
					},
				},
				{ rulebook: { closing: "evidence" }, jitter },
			),
	},
	{
		name: "forum-two-assigns-in-one-message",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1)
							return fauxAssistantMessage(
								[fauxToolCall("assign_workers", { thread: "T1", workers: many(2) }), fauxToolCall("assign_workers", { thread: "T1", workers: many(3) })],
								{ stopReason: "toolUse" },
							);
						if (!seen.includes("w2 finished")) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					"*": finishAtOnce,
				},
				{ rulebook: { budget: { max_live_workers: 4 } }, jitter },
			),
	},
	{
		name: "forum-sent-back-at-total-cap",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "write a" }] });
						if (!seen.includes("w1 finished its assignment: a")) return call("wait", { timeout_sec: 30 });
						if (!seen.includes("Posted")) return call("post", { thread: "T1", text: "now write b" });
						if (!seen.includes("w1 finished its assignment: b")) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					w1: ({ step }) => {
						if (step === 0) return call("write", { path: "a.txt", content: "a\n" });
						if (step === 1) return call("finish", { summary: "a" });
						if (step === 2) return say("ok");
						if (step === 3) return call("write", { path: "b.txt", content: "b\n" });
						if (step === 4) return call("finish", { summary: "b" });
						return say("ok");
					},
				},
				{ rulebook: { budget: { max_workers_total: 1 } }, jitter },
			),
	},
	{
		name: "forum-join-thread-by-posting",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "a", goal: "g" });
						if (step === 1) return call("open_thread", { title: "b", goal: "g" });
						if (step === 2) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "ask in T2" }] });
						if (!seen.includes("[T2] w1: is the API frozen?")) return call("wait", { timeout_sec: 30 });
						if (!seen.includes("Posted")) return call("post", { thread: "T2", text: "yes, frozen" });
						if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					w1: ({ step, seen }) => {
						if (step === 0) return call("post", { thread: "T2", text: "is the API frozen?" });
						if (!seen.includes("[T2] authority: yes, frozen")) return call("wait", { timeout_sec: 30 });
						if (!seen.includes("Finished;")) return call("finish", { summary: "got the answer" });
						return say("ok");
					},
				},
				{ jitter },
			),
	},
	{
		name: "forum-second-finish-noop",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "a", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "i" }] });
						if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					w1: ({ step }) => (step < 2 ? call("finish", { summary: `report ${step}` }) : say("ok")),
				},
				{ jitter },
			),
	},
	{
		name: "forum-manager-refusal",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("write", { path: "mine.txt", content: "x\n" });
						if (step === 1) return call("open_thread", { title: "t", goal: "g" });
						if (step === 2) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "write w.txt" }] });
						if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
						if (!seen.includes("[main")) return call("bash", { command: "git add -A && git commit -qm done && git log --oneline -1 | cat && echo '[main ok]'" });
						return say("done");
					},
					w1: ({ step }) => (step === 0 ? call("write", { path: "w.txt", content: "w\n" }) : step === 1 ? call("finish", { summary: "wrote w.txt" }) : say("ok")),
				},
				{ jitter },
			),
	},
	{
		name: "forum-player-edits",
		group: "forum",
		run: (jitter) =>
			runScripted({ authority: ({ step }) => (step === 0 ? call("write", { path: "a.txt", content: "a\n" }) : say("done")) }, { rulebook: { authority: "player" }, jitter }),
	},
	{
		name: "forum-commit-policy-leave",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: [{ name: "w1", persona: "p", instructions: "i" }] });
						if (!seen.includes("w1 finished")) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					w1: ({ step }) => {
						if (step === 0) return call("write", { path: "a.txt", content: "a\n" });
						if (step === 1) return call("bash", { command: "git add -A && git -c user.name=x -c user.email=x@x commit -qm stray" });
						if (step === 2) return call("write", { path: "b.txt", content: "b\n" });
						if (step === 3) return call("finish", { summary: "a and b" });
						return say("ok");
					},
				},
				{ extra: { commitPolicy: "leave" }, jitter },
			),
	},
	{
		name: "forum-six-worker-cap",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return call("open_thread", { title: "t", goal: "g" });
						if (step === 1) return call("assign_workers", { thread: "T1", workers: many(4) });
						if ((seen.match(/finished its assignment/g)?.length ?? 0) < 4) return call("wait", { timeout_sec: 30 });
						if (!seen.includes("Refused by the rulebook (budget.max_workers_total)")) return call("assign_workers", { thread: "T1", workers: many(3) });
						if (!seen.includes("Started w5, w6")) return call("assign_workers", { thread: "T1", workers: many(2) });
						if (!(seen.match(/finished its assignment/g)?.length === 6)) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					"*": finishAtOnce,
				},
				// a live cap above the total cap: a finished worker's last turn may still be running when the authority
				// assigns again, and the live cap would then refuse first (which one does depends on timing)
				{ rulebook: { budget: { max_live_workers: 8 } }, jitter },
			),
	},
	{
		name: "forum-min-team",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					authority: ({ step, seen }) => {
						if (step === 0) return say("I can do this alone. Done.");
						if (step === 1) return call("open_thread", { title: "t", goal: "g" });
						if (step === 2) return call("assign_workers", { thread: "T1", workers: many(3) });
						if ((seen.match(/finished its assignment/g)?.length ?? 0) < 3) return call("wait", { timeout_sec: 30 });
						return say("done");
					},
					"*": finishAtOnce,
				},
				{ rulebook: { budget: { min_workers_total: 3 } }, jitter },
			),
	},
	{
		name: "forum-wake-limit",
		group: "forum",
		run: (jitter) => runScripted({ authority: () => say("No.") }, { rulebook: { budget: { min_workers_total: 3 } }, extra: { maxAuthorityWakes: 3 }, jitter }),
	},

	// ---------- evomas.test.ts ----------
	{
		name: "vote-three-workers",
		group: "vote",
		run: (jitter) =>
			runScripted(
				{
					worker1: writer("a.txt"),
					worker2: writer("b.txt"),
					worker3: writer("c.txt"),
					reader: (t) => {
						if (t.step === 0) return call("ls", { path: "." });
						return say(`worker2's patch is right.\n\n\`\`\`diff\n${reportOf(promptOf(t), "worker2")}\n\`\`\``);
					},
				},
				{ mode: "vote", extra: { agentsPerLayer: 3, instanceId: "demo__demo-1", commitPolicy: "leave" }, jitter },
			),
	},
	{
		name: "vote-empty-worker",
		group: "vote",
		run: (jitter) =>
			runScripted({ worker1: writer("a.txt"), worker2: () => say("I looked and changed nothing."), reader: () => say("Nothing to add.") }, { mode: "vote", extra: { agentsPerLayer: 2 }, jitter }),
	},
	{
		name: "vote-combined-patch",
		group: "vote",
		run: (jitter) =>
			runScripted(
				{
					worker1: writer("x.py", "a = 2\nb = 1\n"),
					worker2: writer("x.py", "a = 1\nb = 2\n"),
					reader: () => say("diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n-a = 1\n-b = 1\n+a = 2\n+b = 2\n"),
				},
				{ mode: "vote", files: { "x.py": "a = 1\nb = 1\n" }, extra: { agentsPerLayer: 2, commitPolicy: "commit" }, jitter },
			),
	},
	{
		name: "vote-not-asked-again",
		group: "vote",
		run: (jitter) => runScripted({ worker1: writer("a.txt"), reader: (t) => say(reportOf(promptOf(t), "worker1")) }, { mode: "vote", extra: { agentsPerLayer: 1 }, jitter }),
	},
	{
		name: "vote-live-cap",
		group: "vote",
		run: (jitter) =>
			runScripted(
				{ worker1: writer("a"), worker2: writer("b"), worker3: writer("c"), worker4: writer("d"), reader: () => say("none") },
				{ mode: "vote", rulebook: { budget: { max_live_workers: 2 } }, extra: { agentsPerLayer: 4 }, jitter },
			),
	},
	{
		name: "vote-own-copy-refusal",
		group: "vote",
		run: (jitter) => {
			let repo = "";
			return runScripted(
				{
					worker1: ({ step, seen }) => {
						const own = /available in (\S+)\./.exec(seen)?.[1] ?? "";
						if (step === 0) return call("write", { path: `${repo}/shared.txt`, content: "x\n" });
						if (step === 1) return call("write", { path: `${own}/own.txt`, content: "x\n" });
						return say("done");
					},
					reader: () => say("none"),
				},
				{
					mode: "vote",
					extra: (r) => {
						repo = r;
						return { agentsPerLayer: 1, instruction: `The repository is available in ${r}.` };
					},
					jitter,
				},
			);
		},
	},
	{
		name: "peer-review-layers",
		group: "peer-review",
		run: (jitter) =>
			runScripted(
				{
					creator1: writer("a.txt"),
					creator2: writer("b.txt"),
					reader: (t) => {
						const p = promptOf(t);
						const seen = blocks(p);
						if (t.step === 0) return call("grep", { pattern: "x" });
						if (seen.length === 2) return say(`Reviewed. creator2 is right:\n\n\`\`\`diff\n${reportOf(p, "creator2")}\n\`\`\``);
						if (seen.length === 4) return say(`Revised:\n${reportOf(p, "creator2")}`);
						return say(reportOf(p, "reviser1").replace(/^Revised:\n/, ""));
					},
				},
				{ mode: "peer-review", extra: { agentsPerLayer: 2, commitPolicy: "leave" }, jitter },
			),
	},
];
