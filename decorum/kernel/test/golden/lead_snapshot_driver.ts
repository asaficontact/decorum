// EXPERIMENT ONLY (branch experiment/adversarial-v2-lead): one faux lead trial of a GIVEN kernel, for the lead-mode
// feature-off snapshot (lead_snapshot.ts). It is run as a child process so the kernel under test can be another checkout
// (origin/main's 575132d1 kernel, where the snapshot was recorded, or this branch's):
//
//   node test/golden/lead_snapshot_driver.ts <kernelDir> <scenario> <versionDir> <root> [adversary-json]
//
// <root> is an empty folder: the driver makes <root>/repo (a git repo with one commit), <root>/out (the trial's
// output folder), <root>/work, and writes <root>/calls.jsonl, one line per model call: the agent, its system prompt
// (paths and dates replaced) as sha256, and its tool names. Scenarios:
//   smoke   faux.ts smokeLead and smokeSubagent (what `--faux smoke --mode lead` runs)
//   roles   a scripted lead: an investigator and an implementer in parallel; then a reviewer forked from the lead and
//           a follow-up to the implementer; then the lead edits and ends
// The optional adversary JSON is RuntimeOptions.adversary (this branch only; absent for the snapshot).

import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { appendFileSync, mkdirSync, realpathSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fauxProvider } from "@earendil-works/pi-ai";
import type { AssistantMessage, Context } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";

const [kernelDir, scenario, versionDir, rootArg, adversaryJson] = process.argv.slice(2);
if (!kernelDir || !scenario || !versionDir || !rootArg) {
	process.stderr.write("usage: lead_snapshot_driver.ts <kernelDir> <smoke|roles> <versionDir> <root> [adversary-json]\n");
	process.exit(2);
}

// the trial sees real paths (pi prints its cwd), so the placeholders replace the real path of the root
const root = realpathSync(rootArg);
const faux = await import(join(kernelDir, "src", "faux.ts"));
const { ForumRuntime } = await import(join(kernelDir, "src", "trial.ts"));
const { BASE_RULEBOOK } = await import(join(kernelDir, "src", "rulebook.ts"));

const repo = join(root, "repo");
const outDir = join(root, "out");
const workDir = join(root, "work");
mkdirSync(repo, { recursive: true });
mkdirSync(workDir, { recursive: true });
const g = (...args: string[]) => execFileSync("git", args, { cwd: repo, stdio: "pipe" });
g("init", "-q", "-b", "main");
writeFileSync(join(repo, "README.md"), "base\n");
writeFileSync(join(repo, "app.py"), "def add(a, b):\n    return a + b\n");
g("add", "-A");
g("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-qm", "base");

type Action = { text: string } | { calls: Array<{ tool: string; input: Record<string, unknown> }> };
const act = (tool: string, input: Record<string, unknown> = {}): Action => ({ calls: [{ tool, input }] });

/** The roles scenario's lead. */
const rolesLead = (t: { made: Array<{ tool: string; input: Record<string, unknown> }>; seen: string }): Action => {
	const made = (tool: string, pred: (i: Record<string, unknown>) => boolean = () => true) => t.made.some((c) => c.tool === tool && pred(c.input));
	if (!made("spawn_subagent"))
		return {
			calls: [
				{ tool: "spawn_subagent", input: { role: "investigator", task: "Investigate app.py: find why add() is wrong for strings and recommend a change." } },
				{ tool: "spawn_subagent", input: { role: "implementer", task: "Write impl.txt with one line saying who wrote it, then report." } },
			],
		};
	if (!made("spawn_subagent", (i) => i.fork === "lead"))
		return {
			calls: [
				{ tool: "spawn_subagent", input: { role: "reviewer", fork: "lead", task: "Review the change in the working tree (git diff) and report." } },
				{ tool: "message_subagent", input: { name: "sub-2", message: "Append the line 'follow-up' to impl.txt, then report." } },
			],
		};
	if (!made("write")) return act("write", { path: "app.py", content: "def add(a, b):\n    return a + b  # numbers only\n" });
	if (!made("bash")) return act("bash", { command: "cat impl.txt app.py" });
	return { text: "Done: investigated, implemented, reviewed." };
};

/** The roles scenario's subagents: what each prompt asks, counted from the calls since that prompt. */
const rolesSubagent = (t: { agent: string; prompt: string; sincePrompt: Array<{ tool: string }>; lastResults: Array<{ tool: string; text: string }> }): Action => {
	const did = (tool: string) => t.sincePrompt.some((c) => c.tool === tool);
	if (t.prompt.startsWith("Investigate")) {
		if (!did("read")) return act("read", { path: "app.py" });
		return { text: "Cause: add() concatenates strings. Recommended change:\n```diff\n-    return a + b\n+    return float(a) + float(b)\n```" };
	}
	if (t.prompt.startsWith("Write ")) {
		if (!did("write")) return act("write", { path: "impl.txt", content: `written by ${t.agent}\n` });
		return { text: "Wrote impl.txt." };
	}
	if (t.prompt.startsWith("Append ")) {
		if (!did("bash")) return act("bash", { command: "echo 'follow-up' >> impl.txt" });
		return { text: "Appended to impl.txt." };
	}
	if (t.prompt.startsWith("Review ")) {
		if (!did("bash")) return act("bash", { command: "git status --porcelain" });
		return { text: `Reviewed: ${t.lastResults.find((r) => r.tool === "bash")?.text.trim() || "no output"}.` };
	}
	return { text: `I did not understand: ${t.prompt.slice(0, 80)}` };
};

const scripts = scenario === "smoke" ? { manager: faux.smokeManager, lead: faux.smokeLead, subagent: faux.smokeSubagent } : { manager: faux.smokeManager, lead: rolesLead, subagent: rolesSubagent };
if (scenario !== "smoke" && scenario !== "roles") throw new Error(`unknown scenario ${scenario}`);
const respond: (ctx: Context) => AssistantMessage = faux.fauxResponder(scripts);

const modelRuntime = await ModelRuntime.create({ authPath: join(workDir, "auth.json"), modelsPath: join(workDir, "models.json") });
const cost = { input: 1, output: 2, cacheRead: 0.1, cacheWrite: 0 };
const provider = fauxProvider({ provider: "snap", models: [{ id: "lead", cost }, { id: "sub", cost }] });
modelRuntime.registerNativeProvider(provider.provider);
const norm = (s: string) =>
	s
		.split(root)
		.join("<root>")
		.replace(/\S*\/node_modules\//g, "<node_modules>/")
		.replace(/\d{4}-\d{2}-\d{2}/g, "<date>");
const sha = (s: string) => createHash("sha256").update(s, "utf8").digest("hex");
provider.setResponses(
	Array.from({ length: 500 }, () => (ctx: Context) => {
		const who = faux.identifyAgent(ctx) as { name: string };
		const line = { agent: who.name, system_sha256: sha(norm(String(ctx.systemPrompt ?? ""))), tools: (ctx.tools ?? []).map((x) => x.name).sort() };
		appendFileSync(join(root, "calls.jsonl"), JSON.stringify(line) + "\n");
		// SNAP_DUMP=1: the normalised system prompts too, to see what differs when a snapshot does not match
		if (process.env.SNAP_DUMP) appendFileSync(join(root, "systems.txt"), `=== ${who.name}\n${norm(String(ctx.systemPrompt ?? ""))}\n`);
		return respond(ctx);
	}),
);

const rulebook = { ...BASE_RULEBOOK, budget: { ...BASE_RULEBOOK.budget, min_workers_total: 0, max_workers_total: 6, max_live_workers: 4 } };
mkdirSync(outDir, { recursive: true });
const rt = new ForumRuntime({
	instruction: "Do the task.",
	repo,
	outDir,
	mode: "lead",
	rulebook,
	versionDir,
	modelRuntime,
	authorityModel: modelRuntime.getModel("snap", "lead"),
	workerModel: modelRuntime.getModel("snap", "sub"),
	authorityThinking: "off",
	workerThinking: "off",
	workDir,
	commitPolicy: "leave",
	wallClockSec: 600,
	log: (line: string) => appendFileSync(join(outDir, "runtime.log"), line + "\n"),
	...(adversaryJson ? { adversary: JSON.parse(adversaryJson) } : {}),
});
await rt.run();
