// Lead mode (Evolver_prompt PLAN section 2, 2.7): `--mode lead` dispatch and CLI; the hard caps (total, live, and
// parallel sibling calls counted before any await); forks from the lead and from a subagent (own folder, parentSession
// header, the source's context present); follow-ups (refused while running); role cards (no_edit drops edit and
// write); the summary's `lead` member and TR-7 validity; one .jsonl per session folder; limits stop the lead and its
// subagents; the faux lead end to end from the command line.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { fauxAssistantMessage, fauxToolCall } from "@earendil-works/pi-ai";
import type { Context } from "@earendil-works/pi-ai";
import { leadMarker } from "../src/constants.ts";
import { identifyAgent, leadTurnOf, smokeLead, smokeSubagent } from "../src/faux.ts";
import type { LeadSummary } from "../src/modes/lead.ts";
import type { LegacySummary } from "../src/modes/legacy_trace.ts";
import { ForumRuntime } from "../src/trial.ts";
import type { Policy } from "./helpers.ts";
import { BASE_DIR, call, gitOut, gitRepo, runTrial, say, scriptedRuntime, tempDir } from "./helpers.ts";

const MAIN = join(import.meta.dirname, "..", "src", "main.ts");
const LEAD_MD = "# How to lead this task\n\nLEAD-PLAYBOOK-MARK: you own the result.\n";

type LeadRun = LegacySummary & { lead: LeadSummary };

/** A copy of v000-base (no rule tests) with playbook/lead.md. */
function leadVersion(leadMd: string | null = LEAD_MD): string {
	const dir = join(tempDir("decorum-lead-version-"), "v001-lead");
	cpSync(BASE_DIR, dir, { recursive: true, filter: (src) => !src.endsWith(".test.ts") });
	if (leadMd !== null) writeFileSync(join(dir, "playbook", "lead.md"), leadMd);
	return dir;
}

/** A lead trial on scripted agents (helpers.ts runTrial: policies by agent name, "lead", "sub-1", ..., "*"). */
async function runLead(policies: Record<string, Policy>, opts: { budget?: { max_workers_total?: number | null; max_live_workers?: number; usd_per_trial?: number }; wallClockSec?: number; versionDir?: string } = {}) {
	const r = await runTrial(policies, {
		mode: "lead",
		rulebook: { budget: { ...opts.budget } },
		extra: { versionDir: opts.versionDir ?? leadVersion(), ...(opts.wallClockSec !== undefined ? { wallClockSec: opts.wallClockSec } : {}) },
	});
	return { ...r, summary: r.summary as LeadRun };
}

/** The .jsonl files of each folder under sessions/. */
function sessionFiles(outDir: string): Record<string, string[]> {
	const root = join(outDir, "sessions");
	return Object.fromEntries(readdirSync(root).sort().map((d) => [d, readdirSync(join(root, d)).filter((f) => f.endsWith(".jsonl"))]));
}
const header = (outDir: string, name: string) => {
	const [f] = sessionFiles(outDir)[name]!;
	return JSON.parse(readFileSync(join(outDir, "sessions", name, f!), "utf8").split("\n")[0]!) as { type: string; parentSession?: string; cwd: string };
};
/** One assistant message with several tool calls (pi runs them in parallel). */
const parallel = (...cs: [string, Record<string, unknown>][]) => fauxAssistantMessage(cs.map(([n, a]) => fauxToolCall(n, a)), { stopReason: "toolUse" });
const toolNames = (ctx: Context) => (ctx.tools ?? []).map((t) => t.name).sort();
/** The tool results after the agent's last response. */
const results = (ctx: Context): { tool: string; text: string; isError: boolean }[] => [...leadTurnOf(ctx, "x", "lead").lastResults];

/** A subagent policy: write `<name>.txt`, then report. */
const writer: Policy = ({ ctx }) => {
	const t = leadTurnOf(ctx, identifyAgent(ctx).name, "subagent");
	if (t.sincePrompt.length === 0) return call("write", { path: `${t.agent}.txt`, content: `${t.agent}\n` });
	return say(`Wrote ${t.agent}.txt.`);
};

function cli(args: string[]) {
	const r = spawnSync(process.execPath, [MAIN, ...args], { encoding: "utf8", env: { ...process.env, MOONSHOT_API_KEY: "", OPENROUTER_API_KEY: "" }, timeout: 60_000 });
	return { code: r.status, out: r.stdout, err: r.stderr };
}

// ---------------------------------------------------------------------------------------------------------
// The faux lead end to end (PLAN 2.6), from the command line

test("--mode lead --faux smoke: two parallel subagents, a fork of sub-1, a follow-up to sub-2; sessions, summary and repo", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--version-dir", leadVersion(), "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--mode", "lead", "--faux", "smoke"]);
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8")) as LeadRun;
	assert.equal(s.mode, "lead");
	assert.equal(s.end_reason, "authority_done");
	assert.deepEqual([s.valid, s.validity, s.infra_reason], [true, "valid", null]);
	assert.deepEqual(s.agents.map((a) => [a.name, a.role]), [["lead", "lead"], ["sub-1", "subagent"], ["sub-2", "subagent"], ["sub-3", "subagent"]]);
	assert.deepEqual(s.models, { authority: "faux/manager", worker: "faux/member", authority_thinking: "high", worker_thinking: "high" });
	assert.deepEqual(
		{ ...s.lead, subagents: s.lead.subagents.map(({ cost_usd, ...x }) => (assert.ok(cost_usd > 0), x)) },
		{
			max_subagents: 6,
			max_live: 4,
			spawns: 3,
			messages: 1,
			subagents: [
				{ name: "sub-1", role: null, fork_of: null, tasks: 1, status: "done" },
				{ name: "sub-2", role: null, fork_of: null, tasks: 2, status: "done" },
				{ name: "sub-3", role: null, fork_of: "sub-1", tasks: 1, status: "done" },
			],
		},
	);
	// exactly one .jsonl per session folder; the fork's header names sub-1's file as its parent
	const files = sessionFiles(out);
	assert.deepEqual(Object.keys(files), ["lead", "sub-1", "sub-2", "sub-3"]);
	for (const [d, fs] of Object.entries(files)) assert.equal(fs.length, 1, d);
	assert.equal(header(out, "sub-3").parentSession, join(out, "sessions", "sub-1", files["sub-1"]![0]!));
	assert.equal(header(out, "sub-1").parentSession, undefined);
	for (const a of s.agents) assert.ok(a.session_file?.startsWith(`sessions/${a.name}/`), a.name);
	// the work: both files, the fork's appended line; committed at the end (commit policy commit)
	assert.equal(readFileSync(join(repo, "DECORUM_LEAD_A.md"), "utf8"), "written by sub-1\nappended by a fork (sub-3)\n");
	assert.equal(readFileSync(join(repo, "DECORUM_LEAD_B.md"), "utf8"), "written by sub-2\n");
	assert.equal(gitOut(repo, "status", "--porcelain"), "");
	assert.equal(s.auto_committed, true);
	assert.match(readFileSync(join(out, "runtime.log"), "utf8"), /mode=lead .* max_subagents=6 max_live=4/);
});

test("--mode lead: the mode list, no rule modes but all=enforce, the worker model required, faux deadlock refused", () => {
	const base = ["run", "--version-dir", leadVersion(), "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--mode", "lead"];
	const describe = cli([...base, "--faux", "smoke", "--rule-mode", "all=describe_only"]);
	assert.equal(describe.code, 2);
	assert.match(describe.err, /--mode lead loads no rule; only all=enforce is accepted/);
	const noWorker = cli([...base, "--manager-model", "moonshotai/kimi-k3"]);
	assert.equal(noWorker.code, 2);
	assert.match(noWorker.err, /--member-model \(or --worker-model\) is required in lead mode/);
	const deadlock = cli([...base, "--faux", "deadlock"]);
	assert.equal(deadlock.code, 2);
	assert.match(deadlock.err, /--faux deadlock is a forum-mode script/);
	const usage = cli(["--help"]);
	assert.match(usage.err, /--mode forum\|single\|vote\|peer-review\|lead/);
});

test("a broken role card is a configuration error in lead mode (exit 2, naming the file)", () => {
	const v = leadVersion();
	writeFileSync(join(v, "team", "reviewer.md"), "no front matter\n");
	const r = cli(["run", "--version-dir", v, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--mode", "lead", "--faux", "smoke"]);
	assert.equal(r.code, 2, r.err);
	assert.match(r.err, /reviewer\.md: a role card starts with YAML front matter/);
});

// ---------------------------------------------------------------------------------------------------------
// Dispatch, prompts, tools

test("dispatch: the lead runs with the full coding tools plus the two team tools; its prompt is the frame then playbook/lead.md", async () => {
	let leadTools: string[] = [];
	let leadPrompt = "";
	let subTools: string[] = [];
	let subPrompt = "";
	const { summary, runtime, outDir } = await runLead({
		lead: ({ step, ctx }) => {
			if (step === 0) {
				leadTools = toolNames(ctx);
				leadPrompt = String(ctx.systemPrompt);
				return call("spawn_subagent", { task: "Write your file." });
			}
			return say("Done.");
		},
		"sub-1": (t) => {
			subTools = toolNames(t.ctx);
			subPrompt = String(t.ctx.systemPrompt);
			return writer(t);
		},
	});
	assert.deepEqual(leadTools, ["bash", "edit", "find", "grep", "ls", "message_subagent", "read", "spawn_subagent", "write"]);
	assert.deepEqual(subTools, ["bash", "edit", "find", "grep", "ls", "read", "write"], "subagents have no spawn tools (one level deep)");
	assert.ok(leadPrompt.includes("# Your role: the lead of a team of subagents"));
	assert.ok(leadPrompt.includes("up to 6 subagents in this trial, and up to 4 may run at once"));
	assert.ok(leadPrompt.includes("- implementer: ") && leadPrompt.includes("- reviewer: ") && leadPrompt.includes("(no edit or write tool)"), "the version's roles");
	assert.ok(leadPrompt.indexOf("LEAD-PLAYBOOK-MARK") > leadPrompt.indexOf("## Finishing"), "playbook/lead.md follows the frame");
	assert.ok(leadPrompt.includes(leadMarker("lead", "lead")));
	assert.ok(subPrompt.includes('# Your role: subagent "sub-1" of the lead'));
	assert.ok(!subPrompt.includes(readFileSync(join(BASE_DIR, "playbook", "member.md"), "utf8").trimEnd().slice(0, 60)), "playbook/member.md is the forum's and is not in a subagent's prompt");
	assert.ok(!subPrompt.includes("## Role:"), "no role given");
	assert.ok(!subPrompt.includes("LEAD-PLAYBOOK-MARK"));
	assert.equal(runtime.versionDir !== null && runtime.lead !== null, true);
	assert.equal(summary.lead.subagents[0]!.status, "done");
	assert.equal(header(outDir, "sub-1").cwd, runtime.o.repo, "subagents work in the shared checkout");
	assert.equal(existsSync(join(runtime.o.repo, "sub-1.txt")), true);
});

test("without playbook/lead.md the lead's prompt is the frame alone; team.max null falls back to 6", async () => {
	let prompt = "";
	const { summary } = await runLead(
		{
			lead: ({ ctx }) => {
				prompt = String(ctx.systemPrompt);
				return say("Nothing to do.");
			},
		},
		{ versionDir: leadVersion(null), budget: { max_workers_total: null } },
	);
	assert.ok(prompt.includes("## Finishing\n\nFinish when the task is done and checked: end your turn with a short summary of what changed and how it was verified. Ending your turn ends the trial.\n\n" + leadMarker("lead", "lead")));
	assert.deepEqual(summary.lead, { max_subagents: 6, max_live: 4, spawns: 0, messages: 0, subagents: [] });
	assert.equal(summary.valid, true);
	assert.deepEqual(summary.agents.map((a) => a.name), ["lead"]);
});

test("a role card with tools: no_edit gives a read-only subagent (no edit, no write); its card text is in its prompt; an unknown role is an error", async () => {
	let tools: string[] = [];
	let prompt = "";
	let unknown = "";
	const { summary } = await runLead({
		lead: ({ step, ctx }) => {
			if (step === 0) return call("spawn_subagent", { task: "Review the change.", role: "reviewer" });
			if (step === 1) return call("spawn_subagent", { task: "Do it.", role: "architect" });
			unknown = results(ctx)[0]!.text;
			return say("Done.");
		},
		"sub-1": ({ ctx }) => {
			tools = toolNames(ctx);
			prompt = String(ctx.systemPrompt);
			return say("Looks fine.");
		},
	});
	assert.deepEqual(tools, ["bash", "find", "grep", "ls", "read"]);
	assert.ok(prompt.includes("## Role: reviewer\n\nYou have no edit or write tool"));
	assert.ok(prompt.includes("You review a change you did not write."), "the role card's body");
	assert.match(unknown, /Unknown role "architect"\. The roles are: implementer, investigator, reviewer, tester\./);
	assert.deepEqual(summary.lead.subagents.map((x) => [x.name, x.role, x.status]), [["sub-1", "reviewer", "done"]]);
	assert.equal(summary.lead.spawns, 1, "a refused call is not a spawn");
});

// ---------------------------------------------------------------------------------------------------------
// Caps

test("team.max: three parallel spawns under a cap of 2 start two; the third is refused naming the cap, before any await", async () => {
	let res: { text: string; isError: boolean }[] = [];
	const { summary, outDir } = await runLead(
		{
			lead: ({ step, ctx }) => {
				if (step === 0) return parallel(...[0, 1, 2].map((i): [string, Record<string, unknown>] => ["spawn_subagent", { task: `Write your file ${i}.` }]));
				if (step === 1) {
					res = results(ctx);
					return call("spawn_subagent", { task: "One more." });
				}
				res.push(...results(ctx));
				return say("Done.");
			},
			"*": writer,
		},
		{ budget: { max_workers_total: 2 } },
	);
	assert.deepEqual(res.map((r) => r.isError), [false, false, true, true]);
	assert.match(res[0]!.text, /^subagent sub-1 \(general\) finished:\nWrote sub-1\.txt\./);
	assert.match(res[1]!.text, /^subagent sub-2 \(general\) finished:\nWrote sub-2\.txt\./);
	assert.match(res[2]!.text, /Refused \(max_subagents\): this trial has started 2 subagents and the limit is 2\./);
	assert.match(res[3]!.text, /Refused \(max_subagents\)/, "the cap holds after the first subagents finished");
	assert.equal(summary.lead.spawns, 2);
	assert.equal(summary.lead.max_subagents, 2);
	assert.deepEqual(Object.keys(sessionFiles(outDir)), ["lead", "sub-1", "sub-2"]);
	assert.deepEqual(summary.refusals.map((r) => [r.agent, r.tool, r.rule]), [["lead", "spawn_subagent", "lead.max_subagents"], ["lead", "spawn_subagent", "lead.max_subagents"]], "refusals are rows of the legacy trace");
	assert.equal(summary.valid, true);
});

test("team.max_live: two parallel spawns under a live cap of 1 run one; the sibling is refused; after it finishes a new one may start", async () => {
	let first: { text: string; isError: boolean }[] = [];
	let second: { text: string; isError: boolean }[] = [];
	const { summary } = await runLead(
		{
			lead: ({ step, ctx }) => {
				if (step === 0) return parallel(["spawn_subagent", { task: "Write your file 0." }], ["spawn_subagent", { task: "Write your file 1." }]);
				if (step === 1) {
					first = results(ctx);
					return call("spawn_subagent", { task: "Write your file again." });
				}
				second = results(ctx);
				return say("Done.");
			},
			"*": writer,
		},
		{ budget: { max_live_workers: 1 } },
	);
	assert.deepEqual(first.map((r) => r.isError), [false, true]);
	assert.match(first[1]!.text, /Refused \(max_live\): 1 subagents are running and the limit is 1 at once\./);
	assert.deepEqual(second.map((r) => r.isError), [false]);
	assert.deepEqual(summary.lead.subagents.map((x) => x.name), ["sub-1", "sub-2"]);
	assert.equal(summary.lead.max_live, 1);
});

// ---------------------------------------------------------------------------------------------------------
// Forks and follow-ups

test("fork from the lead: the subagent starts from a copy of the lead's session (own folder, parentSession header, context present)", async () => {
	let sawLeadContext = false;
	let subPrompt = "";
	const { summary, outDir } = await runLead({
		lead: ({ step }) => {
			if (step === 0) return call("bash", { command: "echo LEAD-CONTEXT-4711" });
			if (step === 1) return call("spawn_subagent", { task: "Report the number the lead printed.", fork: "lead" });
			return say("Done.");
		},
		"sub-1": ({ ctx }) => {
			const t = leadTurnOf(ctx, "sub-1", "subagent");
			sawLeadContext = t.seen.includes("LEAD-CONTEXT-4711") && t.seen.includes("Do the task.");
			subPrompt = String(ctx.systemPrompt);
			assert.equal(t.prompt, "Report the number the lead printed.");
			return say("4711");
		},
	});
	assert.ok(sawLeadContext, "the lead's conversation is in the fork's context");
	assert.ok(subPrompt.includes('subagent "sub-1"') && !subPrompt.includes("the lead of a team"), "the fork runs with its own (subagent) system prompt");
	const files = sessionFiles(outDir);
	assert.equal(files["sub-1"]!.length, 1);
	assert.equal(header(outDir, "sub-1").parentSession, join(outDir, "sessions", "lead", files.lead![0]!));
	assert.deepEqual(summary.lead.subagents.map((x) => [x.name, x.fork_of, x.status]), [["sub-1", "lead", "done"]]);
	// the copy is the fork's own: the fork's answer is in its file, not in the lead's
	assert.ok(readFileSync(join(outDir, "sessions", "sub-1", files["sub-1"]![0]!), "utf8").includes("LEAD-CONTEXT-4711"));
	assert.ok(!readFileSync(join(outDir, "sessions", "lead", files.lead![0]!), "utf8").includes('"text":"4711"'));
});

test("fork from a subagent: context present; forks of an unknown or running subagent are refused", async () => {
	let sawSource = false;
	let res: { text: string; isError: boolean }[] = [];
	const { summary, outDir } = await runLead({
		lead: ({ step, ctx }) => {
			if (step === 0)
				return parallel(
					["spawn_subagent", { task: "Remember the word PELICAN." }],
					["spawn_subagent", { task: "Fork attempt.", fork: "sub-1" }],
					["spawn_subagent", { task: "Fork attempt.", fork: "sub-9" }],
				);
			if (step === 1) {
				res = results(ctx);
				return call("spawn_subagent", { task: "Which word?", fork: "sub-1" });
			}
			res.push(...results(ctx));
			return say("Done.");
		},
		"sub-1": () => say("Remembered."),
		"sub-2": ({ ctx }) => {
			sawSource = leadTurnOf(ctx, "sub-2", "subagent").seen.includes("Remember the word PELICAN.");
			return say("PELICAN");
		},
	});
	assert.deepEqual(res.map((r) => r.isError), [false, true, true, false]);
	assert.match(res[1]!.text, /sub-1 is still running; fork it once its call has returned\./);
	assert.match(res[2]!.text, /No subagent "sub-9" to fork/);
	assert.equal(res[3]!.text, "subagent sub-2 (general) finished:\nPELICAN");
	assert.ok(sawSource);
	assert.equal(header(outDir, "sub-2").parentSession, join(outDir, "sessions", "sub-1", sessionFiles(outDir)["sub-1"]![0]!));
	assert.deepEqual(summary.lead.subagents.map((x) => [x.name, x.fork_of]), [["sub-1", null], ["sub-2", "sub-1"]]);
	assert.equal(summary.lead.spawns, 2);
});

test("message_subagent: refused while the subagent runs and for an unknown name; afterwards it continues the session", async () => {
	let res: { text: string; isError: boolean }[] = [];
	let followUpSeen = "";
	const { summary, outDir } = await runLead({
		lead: ({ step, ctx }) => {
			if (step === 0)
				return parallel(
					["spawn_subagent", { task: "Write your file." }],
					["message_subagent", { name: "sub-1", message: "Too early." }],
					["message_subagent", { name: "sub-7", message: "Who?" }],
				);
			if (step === 1) {
				res = results(ctx);
				return call("message_subagent", { name: "sub-1", message: "Now append a line." });
			}
			res.push(...results(ctx));
			return say("Done.");
		},
		"sub-1": (t) => {
			const lt = leadTurnOf(t.ctx, "sub-1", "subagent");
			if (lt.prompt === "Now append a line.") {
				followUpSeen = lt.seen;
				return say("Appended.");
			}
			return writer(t);
		},
	});
	assert.deepEqual(res.map((r) => r.isError), [false, true, true, false]);
	assert.match(res[1]!.text, /Refused: sub-1 is still running\./);
	assert.match(res[2]!.text, /No subagent "sub-7"\. The subagents are: sub-1\./);
	assert.equal(res[3]!.text, "subagent sub-1 (general) finished:\nAppended.");
	assert.ok(followUpSeen.includes("Write your file.") && followUpSeen.includes("Wrote sub-1.txt."), "the follow-up continues the same session");
	assert.deepEqual(summary.lead.subagents, [{ name: "sub-1", role: null, fork_of: null, tasks: 2, status: "done", cost_usd: summary.lead.subagents[0]!.cost_usd }]);
	assert.equal(summary.lead.messages, 1, "refused follow-ups are not counted");
	assert.deepEqual(Object.values(sessionFiles(outDir)).map((f) => f.length), [1, 1], "a follow-up writes to the same session file");
});

test("a subagent whose model call fails returns its last text and the reason as a tool error; status failed", async () => {
	let res: { text: string; isError: boolean }[] = [];
	const { summary } = await runLead({
		lead: ({ step, ctx }) => {
			if (step === 0) return call("spawn_subagent", { task: "Try." });
			res = results(ctx);
			return say("Done.");
		},
		"sub-1": () => ({ ...say(""), content: [], stopReason: "error", errorMessage: "provider exploded (400)" }),
	});
	assert.equal(res[0]!.isError, true);
	assert.match(res[0]!.text, /^subagent sub-1 \(general\) failed: provider exploded \(400\)\nIts last text:\n\(no text\)/);
	assert.equal(summary.lead.subagents[0]!.status, "failed");
});

// ---------------------------------------------------------------------------------------------------------
// Limits

test("the wall clock stops the lead and its running subagent: end reason budget.wall_clock_sec, status stopped, still valid", async () => {
	const { summary } = await runLead(
		{
			lead: ({ step }) => (step === 0 ? call("spawn_subagent", { task: "Sleep." }) : say("late")),
			"sub-1": ({ step }) => (step === 0 ? call("bash", { command: "sleep 30" }) : say("late")),
		},
		{ wallClockSec: 1 },
	);
	assert.equal(summary.end_reason, "budget.wall_clock_sec");
	assert.deepEqual(summary.lead.subagents.map((x) => [x.name, x.status]), [["sub-1", "stopped"]]);
	assert.ok(summary.duration_sec < 20, `stopped promptly (${summary.duration_sec} s)`);
	assert.equal(summary.valid, true);
	assert.deepEqual(summary.refusals.map((r) => r.rule), ["budget.wall_clock_sec"]);
});

test("the dollar limit stops the trial mid-subagent: end reason budget.usd_per_trial, the subagent stopped", async () => {
	const { summary } = await runLead(
		{
			lead: ({ step }) => (step === 0 ? call("spawn_subagent", { task: "Loop." }) : say("late")),
			"sub-1": ({ step }) => call("bash", { command: `echo ${"x".repeat(2000)} ${step}` }),
		},
		{ budget: { usd_per_trial: 0.05 } },
	);
	assert.equal(summary.end_reason, "budget.usd_per_trial");
	assert.ok(summary.cost_usd >= 0.05);
	assert.deepEqual(summary.lead.subagents.map((x) => [x.name, x.status]), [["sub-1", "stopped"]]);
	assert.equal(summary.valid, true);
});

// ---------------------------------------------------------------------------------------------------------
// The faux scripts and the other modes

test("faux: identifyAgent tells the lead and subagents by the lead-mode marker; forum and comparison agents are unchanged", () => {
	const ctx = (sys: string): Context => ({ systemPrompt: sys, messages: [] });
	assert.deepEqual(identifyAgent(ctx(`x\n${leadMarker("lead", "lead")}\n\npi appended`)), { kind: "lead", name: "lead", role: "lead" });
	assert.deepEqual(identifyAgent(ctx(leadMarker("sub-3", "subagent"))), { kind: "lead", name: "sub-3", role: "subagent" });
	assert.deepEqual(identifyAgent(ctx("<!-- decorum-agent: m1 role: member -->")), { kind: "forum", name: "m1", role: "member" });
	assert.equal(identifyAgent(ctx("plain")).kind, "single");
	// the smoke lead's first move: two fresh spawns in one message
	const first = smokeLead(leadTurnOf(ctx(leadMarker("lead", "lead")), "lead", "lead"));
	assert.ok("calls" in first && first.calls.length === 2 && first.calls.every((c) => c.tool === "spawn_subagent" && c.input.fork === undefined));
	const sub = smokeSubagent(leadTurnOf({ systemPrompt: "", messages: [{ role: "user", content: "Write DECORUM_LEAD_A.md with one line.", timestamp: 0 }] }, "sub-1", "subagent"));
	assert.deepEqual(sub, { calls: [{ tool: "write", input: { path: "DECORUM_LEAD_A.md", content: "written by sub-1\n" } }] });
});

test("the other modes have no lead team and a lead trial needs a version folder", async () => {
	const { rt, authority, worker } = await scriptedRuntime({});
	const o = { instruction: "x", repo: gitRepo(), outDir: tempDir(), modelRuntime: rt, authorityModel: authority, workerModel: worker, authorityThinking: "off" as const, workerThinking: "off" as const, workDir: tempDir(), log: () => undefined };
	assert.equal(new ForumRuntime({ ...o, mode: "single" }).lead, null);
	assert.equal(new ForumRuntime({ ...o, mode: "single", versionDir: BASE_DIR }).versionDir, null, "single mode ignores the version folder");
	assert.throws(() => new ForumRuntime({ ...o, mode: "lead" }), /lead mode needs the version folder/);
	const lead = new ForumRuntime({ ...o, mode: "lead", versionDir: leadVersion() });
	assert.deepEqual([lead.lead?.max, lead.lead?.maxLive, [...lead.lead!.roleCards.keys()]], [6, 4, ["implementer", "investigator", "reviewer", "tester"]]);
	assert.equal(lead.legacy !== null && lead.hooks === null && lead.registry === null, true, "legacy trace, no hooks, no rules");
	rmSync(o.outDir, { recursive: true, force: true });
});
