// The runtime end to end on scripted agents, forum v2 on base-1 (v000-base): the successors of the M0 runtime tests
// (06-test-plan.md, the W4.22 successor table). Rows of that table whose successor lives in another file:
//
//   assigning past the live cap            lifecycle.test.ts "Q-M4-22 invariant 8 ... the held start fires when a slot frees"
//   a worker that stops without finish     lifecycle.test.ts "Q-M4-12 H-10 ... stall at N = member.idle_turns (three model calls)"
//   isolated workspace and merge           tools.test.ts "merge_member (isolated, P0 single task) ..." (Q-M4-24)
//   visibility: participants               rules-behaviour.test.ts "rules behaviour: thread.read"
//   closing: evidence                      rules-behaviour.test.ts "rules behaviour: task.close" (BR-8 paired tests)
//   two assign calls in one message        lifecycle.test.ts "Q-M4-22 invariant 8 ..." (spawns in one action)
//   posting under thread.join: assigned    tools.test.ts "Q-M4-7/H-12 post: ... join (cause post) is refused but the post stands"
//   a second finish is a no-op             tools.test.ts "Q-M4-11 close_task: ... second close is a no-op"
//   the authority's write and edit refused rules-behaviour.test.ts "rules behaviour: manager.edits"
//   leave-policy prompt wording            templates.test.ts snapshots (member.md.j2 under commit policy leave)
//   at most 6 workers                      rules-behaviour.test.ts "rules behaviour: team.max" (plan submission and spawn)
//   minimum team send-back                 rules-behaviour.test.ts "rules behaviour: team.min" (trial.end)

import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { fauxAssistantMessage, fauxToolCall } from "@earendil-works/pi-ai";
import { createAgent } from "../src/agents.ts";
import { currentBrief, fauxMessage, identifyAgent, turnOf } from "../src/faux.ts";
import type { AgentScript, ScriptedCall, ScriptTurn } from "../src/testing.ts";
import { mentionsIn } from "../src/forum.ts";
import type { Schema2Event } from "../src/trace.ts";
import type { ForumRuntime } from "../src/trial.ts";
import { DEFAULT_PORTS } from "../src/trial.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import { TICK_SEC } from "../src/constants.ts";
import type { Policy } from "./helpers.ts";
import { call, gitOut, managerScript as managerScriptOf, memberScript as memberScriptOf, plan, planTask, runTrial, say, workThread } from "./helpers.ts";

/** A level 2 script (testing.ts AgentScript: the helpers' managerScript / memberScript) as a runTrial policy. */
const asPolicy =
	(script: AgentScript): Policy =>
	({ ctx }) => {
		const who = identifyAgent(ctx);
		return fauxMessage(script(turnOf(ctx, who.name, who.kind === "forum" ? who.role : "member") as unknown as ScriptTurn));
	};
const managerScript = (...a: Parameters<typeof managerScriptOf>) => asPolicy(managerScriptOf(...a));
const memberScript = (...a: Parameters<typeof memberScriptOf>) => asPolicy(memberScriptOf(...a));

type Ev = Schema2Event & { [field: string]: unknown };
const events = (outDir: string): Ev[] =>
	readFileSync(join(outDir, "forum.jsonl"), "utf8")
		.trim()
		.split("\n")
		.map((l) => JSON.parse(l) as Ev);

/** The schema 2 summary as these tests read it. */
interface S2 {
	end_reason: string;
	auto_committed: boolean;
	commit_policy: string;
	commits_undone: number;
	base_sha: string | null;
	final_sha: string | null;
	cost_usd: number;
	duration_sec: number;
	rulebook: { limits: { usd_per_trial: number | null; wall_clock_sec: number | null }; forum: { [key: string]: unknown } };
	members: Array<{ name: string; tasks: string[]; state: string; session_file: string | null; usage: { llmCalls: number } }>;
	manager: { session_file: string | null; usage: { llmCalls: number } };
	manager_wakes: number;
	valid: boolean;
	validity: string;
	infra_reason: string | null;
	model_call_retries: { total: number; exhausted: number };
	rules: { [key: string]: { by_hook: { [hook: string]: { refuse: number } } } };
}
const s2 = (x: unknown) => x as S2;

/** A member that writes `<task>.txt` and closes the task with evidence (memberScript). */
const writer = memberScript((task) => [{ tool: "write", input: { path: `${task}.txt`, content: `${task}\n` } }]);

/** The briefs a member has received so far (`[brief] Task Kn`), in order. */
const briefs = (seen: string) => [...seen.matchAll(/\[brief\] Task (K\d+)/g)].map((m) => m[1]!);

test("the manager submits a plan with two tasks and two members (one named, one given the default name); both close and the work is committed", async () => {
	const { summary, repo, outDir } = await runTrial(
		{ manager: managerScript({ plan: plan([planTask("alice"), planTask("m1")], ["alice", {}]) }), "*": writer },
		{ set: { "forum.team.min": 0 } },
	);
	const s = s2(summary);
	assert.equal(s.end_reason, "manager_done");
	assert.equal(s.auto_committed, true, "nobody committed, so the runtime did");
	assert.deepEqual(gitOut(repo, "show", "--name-only", "--format=", "HEAD").split("\n").sort(), ["K1.txt", "K2.txt"]);
	assert.deepEqual(s.members.map((m) => [m.name, m.tasks, m.state]).sort(), [["alice", ["K1"], "idle"], ["m1", ["K2"], "idle"]]);
	for (const f of [s.manager.session_file, ...s.members.map((m) => m.session_file)]) assert.ok(f && existsSync(join(outDir, f)), `${f} exists`);
	assert.ok(s.cost_usd > 0, "cost is accounted");
	const evs = events(outDir);
	assert.deepEqual(evs.filter((e) => e.kind === "task_closed").map((e) => e.task).sort(), ["K1", "K2"], "each task closes once");
	assert.deepEqual(evs.filter((e) => e.kind === "member_spawned").map((e) => e.member).sort(), ["alice", "m1"]);
});

test("single mode is one pi agent with no forum tools", async () => {
	const { summary, repo } = await runTrial(
		{
			single: ({ step, ctx }) => {
				const tools = (ctx.tools ?? []).map((t) => t.name);
				for (const t of ["open_thread", "submit_plan", "post", "close_task", "assign_workers"]) assert.ok(!tools.includes(t), `single mode has no forum tools: ${tools}`);
				if (step === 0) return call("write", { path: "s.txt", content: "s\n" });
				return say("done");
			},
		},
		{ mode: "single" },
	);
	assert.equal(summary.mode, "single");
	assert.equal(summary.agents.length, 1);
	assert.equal(summary.models.worker, null);
	assert.equal(summary.end_reason, "authority_done", "the comparison modes keep their end reasons");
	assert.ok(existsSync(join(repo, "s.txt")));
	assert.equal(gitOut(repo, "status", "--porcelain"), "", "the work is committed");
});

test("the dollar limit stops every agent with limit_stop, and what was done is still committed", async () => {
	let calls = 0;
	const lines: string[] = [];
	const { summary, repo, outDir } = await runTrial(
		{
			manager: ({ step }) => {
				calls++;
				if (step === 0) return call("write", { path: "partial.txt", content: "p\n" });
				return call("bash", { command: "true" });
			},
		},
		{ set: { "forum.manager.edits": true, "forum.team.min": 0, "limits.usd_per_trial": 0.05 }, cost: { input: 1, output: 1, cacheRead: 1, cacheWrite: 1 }, extra: { log: (l) => lines.push(l) } },
	);
	const s = s2(summary);
	assert.equal(s.end_reason, "limits.usd_per_trial");
	// N-2 (M4 review): runtime.log names the limit as forum mode does
	assert.ok(lines.some((l) => l.includes("] stopping: limits.usd_per_trial: ")), lines.join("\n"));
	assert.ok(!lines.some((l) => l.includes("budget.usd_per_trial")));
	assert.ok(s.cost_usd >= 0.05);
	assert.ok(calls < 50, `stopped promptly (${calls} calls)`);
	assert.ok(existsSync(join(repo, "partial.txt")));
	assert.equal(gitOut(repo, "status", "--porcelain"), "");
	assert.deepEqual(events(outDir).filter((e) => e.kind === "limit_stop").map((e) => e.limit), ["limits.usd_per_trial"]);
});

test("the wall clock (a real timer) stops a trial whose agent is stuck in a command", async () => {
	const t0 = Date.now();
	const { summary } = await runTrial(
		{ manager: ({ step }) => (step === 0 ? call("bash", { command: "sleep 30" }) : say("late")) },
		{ set: { "forum.team.min": 0, "limits.wall_clock_sec": 1 } },
	);
	assert.equal(s2(summary).end_reason, "limits.wall_clock_sec");
	assert.ok(Date.now() - t0 < 15_000, "the stuck command was aborted");
});

test("a post reaches a busy manager between its tool calls (steering)", async () => {
	const { summary, outDir } = await runTrial(
		{
			manager: ({ step, seen }) => {
				if (step === 0) return call("submit_plan", plan([planTask("m1")], ["m1"]));
				// stay busy with commands instead of waiting; the post must arrive anyway
				if (!seen.includes("m1: hello from m1")) return call("bash", { command: "sleep 0.2" });
				if (!seen.includes("[K1] closed by m1")) return call("wait", { timeout_sec: 30 });
				return say("got it");
			},
			m1: memberScript(() => [{ tool: "post", input: { thread: "T1", text: "hello from m1 @manager" } }]),
		},
		{ set: { "forum.team.min": 0 } },
	);
	assert.equal(s2(summary).end_reason, "manager_done");
	assert.ok(events(outDir).some((e) => e.kind === "task_closed" && e.task === "K1"));
});

test("reopen_task returns a closed task to its owner, who works it again in the same session", async () => {
	const { summary, repo, outDir } = await runTrial(
		{
			manager: ({ seen, made }) => {
				const did = (tool: string) => (made ?? []).some((c) => c.tool === tool);
				if (!did("submit_plan")) return call("submit_plan", plan([planTask("m1")], ["m1"]));
				const closes = seen.split("[K1] closed by m1").length - 1;
				if (closes === 0) return call("wait", { timeout_sec: 30 });
				if (!did("reopen_task")) return call("reopen_task", { task: "K1", reason: "Also write v2.txt." });
				if (closes < 2) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			m1: ({ seen, made }) => {
				const n = briefs(seen).length;
				const writes = (made ?? []).filter((c) => c.tool === "write").length;
				const closes = (made ?? []).filter((c) => c.tool === "close_task").length;
				if (n === 0) return say("no task yet");
				if (writes < n) return call("write", { path: `v${n}.txt`, content: `${n}\n` });
				if (closes < n) return call("close_task", { task: "K1", summary: `v${n}`, evidence: `$ cat v${n}.txt\n${n}` });
				return say("ok");
			},
		},
		{ set: { "forum.team.min": 0 } },
	);
	const s = s2(summary);
	assert.equal(s.end_reason, "manager_done");
	assert.ok(existsSync(join(repo, "v1.txt")) && existsSync(join(repo, "v2.txt")));
	const evs = events(outDir);
	assert.equal(evs.filter((e) => e.kind === "task_reopened" && e.task === "K1").length, 1);
	assert.equal(evs.filter((e) => e.kind === "task_closed" && e.task === "K1").length, 2);
	assert.equal(evs.filter((e) => e.kind === "member_spawned").length, 1, "one spawn: the reopened task runs in m1's session");
	const m1 = s.members.find((m) => m.name === "m1")!;
	assert.deepEqual(m1.tasks, ["K1"]);
});

test("a stop while a member has queued messages ends the trial; nothing keeps running", async () => {
	const t0 = Date.now();
	const { summary, runtime } = await runTrial(
		{
			manager: ({ step }) => (step === 0 ? call("submit_plan", plan([planTask("m1")], ["m1"])) : call("post", { thread: "T1", text: `@m1 keep going ${step}` })),
			m1: () => call("bash", { command: "sleep 0.3" }),
		},
		{ set: { "forum.team.min": 0, "limits.wall_clock_sec": 2 } },
	);
	assert.equal(s2(summary).end_reason, "limits.wall_clock_sec");
	assert.ok(Date.now() - t0 < 15_000, `run() returned promptly (${Date.now() - t0} ms)`);
	for (const a of runtime.agents.values()) assert.ok(!a.running, `${a.name} is not running`);
	assert.notEqual(runtime.plan.task("K1").state, "closed");
});

test("reopening a task for an existing member does not count against team.max", async () => {
	const { summary, repo, outDir } = await runTrial(
		{
			manager: ({ seen, made }) => {
				const did = (tool: string) => (made ?? []).some((c) => c.tool === tool);
				if (!did("submit_plan")) return call("submit_plan", plan([planTask("m1")], ["m1"]));
				const closes = seen.split("[K1] closed by m1").length - 1;
				if (closes === 0) return call("wait", { timeout_sec: 30 });
				if (!did("reopen_task")) return call("reopen_task", { task: "K1", reason: "Now write b." });
				if (closes < 2) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			m1: ({ seen, made }) => {
				const n = briefs(seen).length;
				const writes = (made ?? []).filter((c) => c.tool === "write").length;
				const closes = (made ?? []).filter((c) => c.tool === "close_task").length;
				if (n === 0) return say("no task yet");
				if (writes < n) return call("write", { path: n === 1 ? "a.txt" : "b.txt", content: "x\n" });
				if (closes < n) return call("close_task", { task: "K1", summary: `pass ${n}`, evidence: "$ ls\nok" });
				return say("ok");
			},
		},
		{ set: { "forum.team.min": 0, "forum.team.max": 1 } },
	);
	const s = s2(summary);
	assert.equal(s.end_reason, "manager_done");
	assert.ok(existsSync(join(repo, "b.txt")));
	assert.equal(events(outDir).filter((e) => e.kind === "decision").length, 0, "no refusal (a decision is logged only for a refuse or a defer)");
	assert.equal(s.rules["team.max"]!.by_hook["member.spawn"]?.refuse ?? 0, 0);
});

test("an @name reaches that member from a thread it is not in and wakes it; a mention of a member who may not read the thread gets the notice without the text", async () => {
	const handled: string[] = [];
	const run = async (set: { [key: string]: string | number }) =>
		runTrial(
			{
				manager: managerScript({ plan: plan([planTask("m1"), planTask("m2")], ["m1", "m2"], [workThread("K1"), workThread("K2")]), settle: ["K1", "K2"] }),
				m1: memberScript((task) => [{ tool: "post", input: { thread: "T2", text: `@m2 please also check the parser (${task})` } }]),
				m2: (t) => {
					const brief = currentBrief(t.seen);
					if (brief === null) return say("no task yet");
					// m2 closes its task only after m1's mention reached it (its own close is not enough)
					if (!/@m2 please also check the parser|You were mentioned in T2, which you may not read\./.test(t.seen)) return say("waiting for m1");
					handled.push(t.seen.includes("please also check the parser") ? "text" : "notice");
					return writer(t);
				},
			},
			{ set: { "forum.team.min": 0, ...set } },
		);
	const { summary, outDir } = await run({});
	assert.equal(s2(summary).end_reason, "manager_done");
	const post = events(outDir).find((e) => e.kind === "post" && (e as { post?: { author: string } }).post?.author === "m1") as { post: { mentions: string[]; thread: string } } | undefined;
	assert.deepEqual(post?.post.mentions, ["m2"]);
	assert.equal(post?.post.thread, "T2");
	assert.equal(handled[0], "text", "m2 (not in T2) got the post's text");
	handled.length = 0;
	// thread.read: participants: m2 may not read T2, so it gets the fixed notice (F-29) and not the text
	const { summary: s2b } = await run({ "forum.thread.read": "participants" });
	assert.equal(s2(s2b).end_reason, "manager_done");
	assert.equal(handled[0], "notice", "m2 got the notice without the post's text");
});

test("under thread.join: open a member that posts in another thread becomes a participant and receives the replies", async () => {
	const { summary } = await runTrial(
		{
			manager: ({ step, seen }) => {
				if (step === 0) return call("submit_plan", plan([planTask("m1"), planTask(null)], ["m1"], [workThread("K1"), workThread("K2")]));
				if (!seen.includes("[T3] m1: is the API frozen?")) return call("wait", { timeout_sec: 30 });
				if (!seen.includes("Posted")) return call("post", { thread: "T3", text: "yes, frozen" });
				if (!seen.includes("[K1] closed by m1")) return call("wait", { timeout_sec: 30 });
				return say("done");
			},
			m1: ({ seen, made }) => {
				const did = (tool: string) => (made ?? []).some((c) => c.tool === tool);
				if (currentBrief(seen) === null) return say("no task yet");
				if (!did("post")) return call("post", { thread: "T3", text: "is the API frozen?" });
				if (!seen.includes("[T3] manager: yes, frozen")) return call("wait", { timeout_sec: 30 });
				if (!did("close_task")) return call("close_task", { task: "K1", summary: "got the answer", evidence: "$ echo frozen\nfrozen" });
				return say("ok");
			},
		},
		{ set: { "forum.team.min": 0, "thread_types.work.thread.join": "open" } },
	);
	const s = s2(summary);
	assert.equal(s.end_reason, "manager_done");
	assert.ok(s.duration_sec < 10, `no message waited out a 30 s wait (${s.duration_sec} s)`);
});

test("mentionsIn finds each @name once and ignores e-mail addresses", () => {
	assert.deepEqual(mentionsIn("@w1 and @api-2, again @w1; mail me@host.com or @@x"), ["w1", "api-2"]);
});

test("under manager.edits: true, and in single mode, the lead agent edits files itself", async () => {
	for (const opts of [{ set: { "forum.manager.edits": true, "forum.team.min": 0 } }, { mode: "single" as const }]) {
		const { summary, repo } = await runTrial(
			{
				manager: ({ step }) => (step === 0 ? call("write", { path: "a.txt", content: "a\n" }) : say("done")),
				single: ({ step }) => (step === 0 ? call("write", { path: "a.txt", content: "a\n" }) : say("done")),
			},
			opts,
		);
		assert.ok(existsSync(join(repo, "a.txt")), JSON.stringify(opts));
		if ("set" in opts) assert.equal(s2(summary).rules["manager.edits"]!.by_hook["tool.call"]?.refuse ?? 0, 0);
		else assert.equal(summary.refusals.length, 0);
	}
});

test("commit policy leave: nothing is committed, and a member's stray commit is undone with its changes kept", async () => {
	const { summary, repo } = await runTrial(
		{
			manager: managerScript({ plan: plan([planTask("m1")], ["m1"]) }),
			m1: memberScript(() => [
				{ tool: "write", input: { path: "a.txt", content: "a\n" } },
				{ tool: "bash", input: { command: "git add -A && git -c user.name=x -c user.email=x@x commit -qm stray" } },
				{ tool: "write", input: { path: "b.txt", content: "b\n" } },
			] as ScriptedCall[]),
		},
		{ set: { "forum.team.min": 0 }, extra: { commitPolicy: "leave" } },
	);
	const s = s2(summary);
	assert.equal(s.end_reason, "manager_done");
	assert.equal(s.commit_policy, "leave");
	assert.equal(s.auto_committed, false);
	assert.equal(s.commits_undone, 1);
	assert.equal(s.final_sha, s.base_sha, "HEAD is back at the base");
	assert.deepEqual(gitOut(repo, "status", "--porcelain").split("\n").sort(), ["?? a.txt", "?? b.txt"], "both changes are in the working tree, uncommitted");
});

test("a benchmark clock tighter than the rulebook's is enforced, and is the one agents are told", async () => {
	let prompt = "";
	const { summary } = await runTrial(
		{
			manager: ({ step, ctx }) => {
				if (step === 0) prompt = String(ctx.systemPrompt);
				return step === 0 ? call("bash", { command: "sleep 30" }) : say("late");
			},
		},
		{ set: { "forum.team.min": 0 }, extra: { wallClockSec: 1 } },
	);
	const s = s2(summary);
	assert.equal(s.end_reason, "limits.wall_clock_sec");
	assert.equal(s.rulebook.limits.wall_clock_sec, 1, "the summary carries the enforced clock");
	assert.match(prompt, /or run for 1 seconds, whichever comes first/, "the guide states the enforced clock");
});

test("a manager that ends while trial.end refuses is stopped by the wake limit, not looped forever", async () => {
	const { summary } = await runTrial({ manager: () => say("No.") }, { extra: { maxAuthorityWakes: 3 } });
	const s = s2(summary);
	assert.equal(s.end_reason, "manager_wake_limit");
	assert.equal(s.manager_wakes, 3);
	assert.equal(s.rules["team.min"]!.by_hook["trial.end"]!.refuse, 3, "base-1's team.min sent the manager back three times");
});

test("two spawning tool calls in one message share the name counter: no name is reused (Q-M4-22)", async () => {
	const { summary, outDir } = await runTrial(
		{
			manager: ({ step, seen }) => {
				if (step === 0)
					return fauxAssistantMessage(
						[
							fauxToolCall("submit_plan", plan([planTask("m1"), planTask("m2")], [{}, {}])),
							fauxToolCall("submit_plan", plan([planTask("m1")], [{}])),
						],
						{ stopReason: "toolUse" },
					);
				return /\[K2\] closed by/.test(seen) && /\[K1\] closed by/.test(seen) ? say("done") : call("wait", { timeout_sec: 30 });
			},
			"*": writer,
		},
		{ set: { "forum.team.min": 0 } },
	);
	assert.equal(s2(summary).end_reason, "manager_done");
	const spawned = events(outDir).filter((e) => e.kind === "member_spawned").map((e) => e.member as string);
	assert.deepEqual(spawned.sort(), ["m1", "m2"], "the second submit_plan is an error; nothing is spawned twice");
});


test("B-2 (M4 review): a model call that fails with an error pi does not retry makes the trial infra_invalid, model_api", async () => {
	// a 429 for an exhausted balance: pi's retry patterns class "billing" as not retryable, so no auto_retry_* event
	const broke = fauxAssistantMessage("", { stopReason: "error", errorMessage: '429 {"error":"Your account is suspended due to insufficient balance; check your billing details"}' });
	const { summary } = await runTrial({ manager: () => broke }, { set: { "forum.team.min": 0 } });
	const s = s2(summary);
	assert.equal(s.end_reason, "manager_done");
	assert.deepEqual([s.valid, s.validity, s.infra_reason], [false, "infra_invalid", "model_api"]);
	assert.deepEqual(s.model_call_retries, { total: 0, exhausted: 1 });
});

test("B-2 (M4 review): a failed model call that pi retries successfully leaves the trial valid", async () => {
	let n = 0;
	const flaky = () => (n++ === 0 ? fauxAssistantMessage("", { stopReason: "error", errorMessage: "503 service unavailable" }) : say("Done."));
	const { summary } = await runTrial({ manager: flaky }, { set: { "forum.team.min": 0 } });
	const s = s2(summary);
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["manager_done", true, "valid", null]);
	assert.deepEqual(s.model_call_retries, { total: 1, exhausted: 0 });
});

/** pi's wording when a provider SDK throws on the kernel's abort: recorded as `stopReason: "error"`, not "aborted". */
const ABORTED_AS_ERROR = "This operation was aborted";

/** Resolves once the trial's AbortSignal fires (limits.ts stop): a scripted model call held until the kernel aborts it. */
const abortedBy = (rt: ForumRuntime) =>
	new Promise<void>((resolve) => (rt.abort.signal.aborted ? resolve() : rt.abort.signal.addEventListener("abort", () => resolve(), { once: true })));

test("B-2 follow-up: a dollar limit that trips while the manager's model call is in flight, aborted and recorded by pi as an error, leaves the trial valid", async () => {
	let runtime!: ForumRuntime;
	let held!: () => void;
	const managerHeld = new Promise<void>((resolve) => (held = resolve));
	const { summary, outDir } = await runTrial(
		{
			manager: async ({ step }) => {
				if (step === 0) return call("submit_plan", plan([planTask("m1")], ["m1"]));
				// the call is in flight until the kernel aborts it; the provider SDK then throws its abort error
				held();
				await abortedBy(runtime);
				throw new Error(ABORTED_AS_ERROR);
			},
			// m1's answer (10,000 output tokens at $1,000 per million) spends the $1 while the manager's call is held
			m1: async () => {
				await managerHeld;
				return say("x".repeat(40_000));
			},
		},
		{ set: { "forum.team.min": 0, "limits.usd_per_trial": 1 }, cost: { input: 0, output: 1000, cacheRead: 0, cacheWrite: 0 }, onRuntime: (r) => (runtime = r) },
	);
	const s = s2(summary);
	assert.ok(runtime.agents.get("manager")!.errors.includes(ABORTED_AS_ERROR), "pi recorded the aborted call as an error");
	assert.deepEqual(events(outDir).filter((e) => e.kind === "limit_stop").map((e) => e.limit), ["limits.usd_per_trial"]);
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["limits.usd_per_trial", true, "valid", null]);
	assert.deepEqual(s.model_call_retries, { total: 0, exhausted: 0 });
});

test("B-2 follow-up: the wall clock running out while the manager's model call is in flight, aborted and recorded by pi as an error, leaves the trial valid", async () => {
	const scheduler = new ManualScheduler();
	let runtime!: ForumRuntime;
	let asked = false;
	const run = runTrial(
		{
			manager: async () => {
				asked = true;
				await abortedBy(runtime);
				throw new Error(ABORTED_AS_ERROR);
			},
		},
		{ set: { "forum.team.min": 0, "limits.wall_clock_sec": 60 }, extra: { scheduler }, onRuntime: (r) => (runtime = r) },
	);
	while (!asked) await new Promise((resolve) => setImmediate(resolve));
	await scheduler.advance(60_000);
	const { summary, outDir } = await run;
	const s = s2(summary);
	assert.ok(runtime.agents.get("manager")!.errors.includes(ABORTED_AS_ERROR), "pi recorded the aborted call as an error");
	assert.deepEqual(events(outDir).filter((e) => e.kind === "limit_stop").map((e) => e.limit), ["limits.wall_clock_sec"]);
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["limits.wall_clock_sec", true, "valid", null]);
	assert.deepEqual(s.model_call_retries, { total: 0, exhausted: 0 });
});

test("B-2 follow-up: a retry of a failed model call that the wall clock aborts in flight is not an exhausted retry", async () => {
	const scheduler = new ManualScheduler();
	let runtime!: ForumRuntime;
	let n = 0;
	const run = runTrial(
		{
			manager: async () => {
				if (n++ === 0) return fauxAssistantMessage("", { stopReason: "error", errorMessage: "503 service unavailable" });
				// pi's retry (auto_retry_start) is in flight when the clock runs out
				await abortedBy(runtime);
				throw new Error(ABORTED_AS_ERROR);
			},
		},
		{ set: { "forum.team.min": 0, "limits.wall_clock_sec": 60 }, extra: { scheduler }, onRuntime: (r) => (runtime = r) },
	);
	while (n < 2) await new Promise((resolve) => setTimeout(resolve, 10));
	await scheduler.advance(60_000);
	const { summary } = await run;
	const s = s2(summary);
	assert.ok(runtime.agents.get("manager")!.errors.includes(ABORTED_AS_ERROR), "pi recorded the aborted retry as an error");
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["limits.wall_clock_sec", true, "valid", null]);
	assert.deepEqual(s.model_call_retries, { total: 1, exhausted: 0 });
});

test("S-2 (M4 review): a member whose session cannot be created is stopped and its task stalled; the trial does not wait on it until the wall clock", async () => {
	let runtime!: ForumRuntime;
	const { summary, outDir } = await runTrial(
		{
			manager: ({ step }) => {
				if (step === 0) return call("submit_plan", plan([planTask("m1")], ["m1"]));
				return runtime.plan.tasks.get("K1")?.state === "stalled" ? say("K1 stalled; ending.") : call("wait", { timeout_sec: 30 });
			},
		},
		{
			set: { "forum.team.min": 0 },
			extra: {
				wallClockSec: 10,
				ports: {
					createAgent: (rt, spec) => (spec.role === "member" ? Promise.reject(new Error("worktree setup failed")) : createAgent(rt, spec)),
				},
			},
			onRuntime: (r) => (runtime = r),
		},
	);
	const s = s2(summary);
	assert.equal(s.end_reason, "manager_done");
	const m1 = s.members.find((m) => m.name === "m1")!;
	assert.equal(m1.state, "stopped");
	const evs = events(outDir);
	assert.ok(evs.some((e) => e.kind === "task_stalled" && e.task === "K1" && e.member === "m1"), "K1 is stalled");
	assert.ok(evs.some((e) => e.kind === "note" && /m1 could not be created \(worktree setup failed\)/.test(String(e.text))), "a kernel note says why");
	assert.ok(!evs.some((e) => e.kind === "member_spawned"), "no session, no member_spawned");
});

test("S-4 (M4 review): an error in the clock.tick timer stops the trial with end_reason error and a summary (infra_invalid, kernel_crash)", async () => {
	const scheduler = new ManualScheduler();
	let open!: () => void;
	const gate = new Promise<void>((resolve) => (open = resolve));
	let asked = false;
	const run = runTrial(
		{
			manager: async () => {
				asked = true;
				await gate;
				return say("Done.");
			},
		},
		{
			set: { "forum.team.min": 0 },
			extra: { scheduler },
			onRuntime: (r) => {
				const raise = r.raise.bind(r);
				r.raise = ((hook, fields, at, opts) => {
					if (hook === "clock.tick") throw new Error("a rule host fault");
					return raise(hook, fields, at, opts);
				}) as typeof r.raise;
			},
		},
	);
	while (!asked) await new Promise((resolve) => setImmediate(resolve));
	await scheduler.advance(TICK_SEC * 1000); // without the catch, the throw escapes the timer here
	open();
	const { summary, outDir } = await run;
	const s = s2(summary);
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["error", false, "infra_invalid", "kernel_crash"]);
	assert.ok(existsSync(join(outDir, "summary.json")));
	assert.ok(events(outDir).some((e) => e.kind === "note" && /clock\.tick failed: a rule host fault/.test(String(e.text))));
});

test("S-4 (M4 review): a failure while building the summary writes it again with end_reason error", async () => {
	let first = true;
	const { summary, outDir } = await runTrial(
		{ manager: () => say("Done.") },
		{
			set: { "forum.team.min": 0 },
			extra: {
				ports: {
					buildSummary: (rt, x) => {
						if (first) {
							first = false;
							throw new Error("a summary fault");
						}
						return DEFAULT_PORTS.buildSummary(rt, x);
					},
				},
			},
		},
	);
	const s = s2(summary);
	assert.deepEqual([s.end_reason, s.validity, s.infra_reason], ["error", "infra_invalid", "kernel_crash"]);
	assert.equal(JSON.parse(readFileSync(join(outDir, "summary.json"), "utf8")).end_reason, "error");
});
