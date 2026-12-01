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
//
// Forum mode (Forum v2 on base-1, v000-base) was re-recorded once at M4 (W4.22): smoke-forum is `--faux smoke`'s C-10
// scripts, and the forum-* scenarios are base-1 trials whose manager only submits its plan, decides requests and
// waits (a wait's result is a forum delivery, which forum views leave out, so the number of waits may vary).

import type { Mode } from "../../src/trial.ts";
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

/** A submit_plan input: task Kn owned by owners[n-1]; the team entries as given (a name or an entry). */
const plan = (owners: string[], team: Array<string | Record<string, string>>) => ({
	tasks: owners.map((owner, i) => ({ title: `Task ${i + 1}`, goal: `K${i + 1}.txt exists.`, instructions: `Write K${i + 1}.txt and close the task.`, owner })),
	team: team.map((m) => (typeof m === "string" ? { name: m } : m)),
});

/**
 * A forum v2 manager that decides from what it was sent only (after `before` steps of the caller's own): it submits
 * the plan, approves every request it is asked to decide, and otherwise waits (a wait's result is a forum delivery,
 * which forum views leave out) until every text of `until` is in its context; then it ends.
 */
const waiter = (p: Record<string, unknown>, until: string[], before = 0) => (t: Turn) => {
	const made = t.made ?? [];
	if (!made.some((c) => c.tool === "submit_plan")) return call("submit_plan", p);
	const asked = [...t.seen.matchAll(/\[(R\d+)\][^\n]*\bdecide\b/g)].map((m) => m[1]!).filter((id, i, a) => a.indexOf(id) === i && !made.some((c) => c.tool === "decide" && c.input.request === id));
	if (asked.length > 0) return call("decide", { request: asked[0], decision: "approve" });
	if (until.every((u) => t.seen.includes(u))) return say(`Done after ${before} step(s) of my own.`);
	return call("wait", { timeout_sec: 600 });
};

/** The task of the member's latest brief. */
const briefTask = (seen: string) => [...seen.matchAll(/\[brief\] Task (K\d+)/g)].at(-1)?.[1] ?? null;

/** A forum v2 member: on each brief, writes <task>.txt, optionally posts in T1, closes the task with evidence. */
const member =
	(o: { post?: boolean; firstWithoutEvidence?: boolean } = {}) =>
	(t: Turn) => {
		const task = briefTask(t.seen);
		if (task === null) return say("I have no task yet.");
		const made = t.made ?? [];
		if (!made.some((c) => c.tool === "write" && c.input.path === `${task}.txt`)) return call("write", { path: `${task}.txt`, content: `${task}\n` });
		if (o.post && !made.some((c) => c.tool === "post" && String(c.input.text).includes(task))) return call("post", { thread: "T1", text: `wrote ${task}.txt` });
		const closes = made.filter((c) => c.tool === "close_task" && c.input.task === task).length;
		if (o.firstWithoutEvidence && closes === 0) return call("close_task", { task, summary: `wrote ${task}.txt` });
		if (closes === 0 || (o.firstWithoutEvidence && closes === 1)) return call("close_task", { task, summary: `wrote ${task}.txt`, evidence: `$ cat ${task}.txt\n${task} (the file holds its task id)` });
		return say(`Done with ${task}.`);
	};

/** A vote worker that writes its own file (or edits a shared one) and leaves it uncommitted. */
const writer = (file: string, content = `${file}\n`) => ({ step }: Turn) => (step === 0 ? call("write", { path: file, content }) : say(`wrote ${file}`));

const promptOf = (t: Turn) => {
	const c = t.ctx.messages[0]!.content;
	return typeof c === "string" ? c : c.map((x) => ("text" in x ? x.text : "")).join("");
};

const reportOf = (prompt: string, w: string) => new RegExp(`--- ${w} ---\\n([\\s\\S]*?)(?:\\n--- [a-z]+\\d+ ---|$)`).exec(prompt)?.[1]?.trim() ?? "";
const blocks = (prompt: string) => [...prompt.matchAll(/^--- ([a-z]+\d+) ---$/gm)].map((m) => m[1]);

export const SCENARIOS: Scenario[] = [
	// ---------- --faux smoke, as the CLI runs it (cli.test.ts's flags) ----------
	{ name: "smoke-forum", group: "forum", run: (jitter) => runSmoke({ mode: "forum", jitter }) },
	{ name: "smoke-single", group: "single", run: (jitter) => runSmoke({ mode: "single", jitter }) },
	{ name: "smoke-vote", group: "vote", run: (jitter) => runSmoke({ mode: "vote", workers: 3, instanceId: "smoke__smoke-1", commitPolicy: "leave", jitter }) },
	{ name: "smoke-peer-review", group: "peer-review", run: (jitter) => runSmoke({ mode: "peer-review", workers: 2, commitPolicy: "leave", jitter }) },

	{
		name: "single-write",
		group: "single",
		run: (jitter) => runScripted({ single: ({ step }) => (step === 0 ? call("write", { path: "s.txt", content: "s\n" }) : say("done")) }, { mode: "single", jitter }),
	},

	// ---------- forum mode v2, base-1 (re-recorded at M4, W4.22; successors of runtime.test.ts's forum trials) ----------
	{
		name: "forum-two-members",
		group: "forum",
		run: (jitter) =>
			runScripted({ manager: waiter(plan(["alice", "m1"], ["alice", {}]), ["[K1] closed by alice", "[K2] closed by m1"]), "*": member({ post: true }) }, { jitter }),
	},
	{
		name: "forum-manager-refusal",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{
					manager: (t) => (t.step === 0 ? call("write", { path: "mine.txt", content: "x\n" }) : waiter(plan(["m1"], ["m1"]), ["[K1] closed by m1"], 1)(t)),
					m1: member(),
				},
				{ jitter },
			),
	},
	{
		name: "forum-team-min-send-back",
		group: "forum",
		run: (jitter) =>
			runScripted(
				{ manager: (t) => (t.step === 0 ? say("I can do this alone. Done.") : waiter(plan(["m1", "m2", "m3"], ["m1", "m2", "m3"]), ["[K1] closed by", "[K2] closed by", "[K3] closed by"], 1)(t)), "*": member() },
				{ set: [], jitter },
			),
	},
	{
		name: "forum-wake-limit",
		group: "forum",
		run: (jitter) => runScripted({ manager: () => say("No.") }, { set: [], extra: { maxAuthorityWakes: 3 }, jitter }),
	},
	{
		name: "forum-close-evidence",
		group: "forum",
		run: (jitter) => runScripted({ manager: waiter(plan(["m1"], ["m1"]), ["[K1] closed by m1"]), m1: member({ firstWithoutEvidence: true }) }, { set: ["forum.team.min=0", "forum.task.close=evidence"], jitter }),
	},
	{
		name: "forum-deferred-close",
		group: "forum",
		run: (jitter) => runScripted({ manager: waiter(plan(["m1"], ["m1"]), ["[K1] closed by m1"]), m1: member() }, { set: ["forum.team.min=0", "forum.task.close=manager"], jitter }),
	},
	{
		name: "forum-live-cap",
		group: "forum",
		run: (jitter) =>
			runScripted({ manager: waiter(plan(["m1", "m2"], ["m1", "m2"]), ["[K1] closed by m1", "[K2] closed by m2"]), "*": member() }, { set: ["forum.team.min=0", "forum.team.max_live=1"], jitter }),
	},
	{
		name: "forum-stall",
		group: "forum",
		run: (jitter) => runScripted({ manager: waiter(plan(["m1"], ["m1"]), ["[K1] m1 stopped without closing"]), m1: () => say("Thinking about it.") }, { jitter }),
	},
	{
		name: "forum-commit-policy-leave",
		group: "forum",
		run: (jitter) => runScripted({ manager: waiter(plan(["m1"], ["m1"]), ["[K1] closed by m1"]), m1: member() }, { extra: { commitPolicy: "leave" }, jitter }),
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
