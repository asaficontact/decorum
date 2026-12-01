// Test helpers: a scratch git repo, and scripted agents on pi's faux provider, one policy per agent name.
// Agents are identified as src/faux.ts identifies them (W4.18): a forum agent by the TP-10 marker line of its system
// prompt (name and role), the comparison modes' agents by their fixed fallbacks (an EvoMAS coding agent by its
// worktree, a reader by the reports it holds, else "single").

import { execFileSync } from "node:child_process";
import { copyFileSync, cpSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import type { AssistantMessage, Context } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";
import type { JsonValue, RuleValue } from "../src/api.ts";
import { currentBrief, hasMade, identifyAgent, settled, transcript, turnOf, undecidedRequests } from "../src/faux.ts";
import type { AgentScript, ScriptAction, ScriptedCall, ScriptTurn } from "../src/testing.ts";
import { call as testingCall, calls as testingCalls, say as testingSay } from "../src/testing.ts";
import type { FauxCall } from "../src/faux.ts";
import type { Rulebook } from "../src/rulebook.ts";
import { BASE_RULEBOOK } from "../src/rulebook.ts";
import type { Mode, RuntimeOptions } from "../src/trial.ts";
import { ForumRuntime } from "../src/trial.ts";

/** v000-base0, the version folder every scripted trial runs unless a test names another. */
export const V0_DIR = join(import.meta.dirname, "..", "..", "versions", "v000-base0");

/**
 * Test-only injection of the version folder (the kernel reads no environment variable for it; main.ts takes
 * `--version-dir`): runTrial passes `versionDir` = this variable, else v000-base0. The mutation test sets it in the
 * child test process it runs against a mutated copy of the version (test/mutation.test.ts, Q-M1-8).
 */
export const TEST_VERSION_DIR_ENV = "DECORUM_TEST_VERSION_DIR";
export function testVersionDir(): string {
	return process.env[TEST_VERSION_DIR_ENV] || V0_DIR;
}

/** v000-base (base-1), the forum v2 version folder the M4 scripted-trial tests run. */
export const BASE_DIR = join(import.meta.dirname, "..", "..", "versions", "v000-base");
/** The version folder of the forum v2 scripted-trial tests: TEST_VERSION_DIR_ENV (the mutation test), else v000-base. */
export function baseVersionDir(): string {
	return process.env[TEST_VERSION_DIR_ENV] || BASE_DIR;
}

/** The fixture rules of test/fixtures/rules (one per hook, W4.13). */
export const FIXTURE_RULES_DIR = join(import.meta.dirname, "fixtures", "rules");

/**
 * A copy of a version folder (default: baseVersionDir()) with fixture rules added: each `fx.*` key is copied from
 * test/fixtures/rules and given its value in the rulebook's `forum` section (the registry's completeness check, R-18,
 * wants every rule key there). Returns the copy's folder.
 */
export function versionWithFixtures(fixtures: { readonly [key: string]: string }, from = baseVersionDir()): string {
	const dir = join(tempDir("decorum-version-"), "v000-base");
	cpSync(from, dir, { recursive: true });
	for (const key of Object.keys(fixtures)) copyFileSync(join(FIXTURE_RULES_DIR, `${key}.ts`), join(dir, "rules", `${key}.ts`));
	const file = join(dir, "rulebook.yaml");
	const lines = readFileSync(file, "utf8").split("\n");
	const at = lines.findIndex((l) => /^forum:\s*$/.test(l));
	if (at < 0) throw new Error(`${file} has no forum section`);
	lines.splice(at + 1, 0, ...Object.entries(fixtures).map(([k, v]) => `  ${k}: ${v}`));
	writeFileSync(file, lines.join("\n"));
	return dir;
}

export function tempDir(prefix = "decorum-test-"): string {
	return mkdtempSync(join(tmpdir(), prefix));
}

export function gitRepo(files: Record<string, string> = { "README.md": "base\n" }): string {
	const dir = tempDir("decorum-repo-");
	const g = (...args: string[]) => execFileSync("git", args, { cwd: dir, stdio: "pipe" });
	g("init", "-q", "-b", "main");
	for (const [name, content] of Object.entries(files)) writeFileSync(join(dir, name), content);
	g("add", "-A");
	g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base");
	return dir;
}

export function gitOut(dir: string, ...args: string[]): string {
	return execFileSync("git", args, { cwd: dir, encoding: "utf8" }).trim();
}

export interface Turn {
	/** Assistant messages this agent has produced so far in its session. */
	step: number;
	/** Every message's text in the agent's context, joined. */
	seen: string;
	ctx: Context;
	/** Every tool call this agent has made so far in its session, in order. */
	made?: readonly FauxCall[];
	/** The tool results after its last response, in call order (empty on the first step). */
	lastResults?: readonly { readonly tool: string; readonly text: string; readonly isError: boolean }[];
}

export type Policy = (t: Turn) => AssistantMessage | Promise<AssistantMessage>;

export const call = (name: string, args: Record<string, unknown>) => fauxAssistantMessage(fauxToolCall(name, args), { stopReason: "toolUse" });
export const say = (text: string) => fauxAssistantMessage(text);

/** The policy name of a model call's agent: the marker's name (forum), else the comparison-mode fallbacks. */
export function agentOf(ctx: Context): string {
	return identifyAgent(ctx).name;
}

let nProviders = 0;

/** A model runtime whose faux provider answers each agent with its own policy. */
export async function scriptedRuntime(policies: Record<string, Policy>, cost = { input: 1, output: 2, cacheRead: 0.1, cacheWrite: 0 }) {
	const provider = `faux${++nProviders}`;
	const rt = await ModelRuntime.create({ authPath: join(tempDir(), "auth.json"), modelsPath: join(tempDir(), "models.json") });
	const faux = fauxProvider({ provider, models: ["manager", "member", "authority", "worker"].map((id) => ({ id, cost })) });
	rt.registerNativeProvider(faux.provider);
	const calls: string[] = [];
	faux.setResponses(
		Array.from({ length: 2000 }, () => async (ctx: Context) => {
			const who = agentOf(ctx);
			calls.push(who);
			const p = policies[who] ?? policies["*"];
			if (!p) return say(`(no policy for ${who})`);
			// made and lastResults are computed only when a policy reads them (a long trial's contexts are large)
			let full: ReturnType<typeof turnOf> | null = null;
			const lazy = () => (full ??= turnOf(ctx, who, who === "manager" ? "manager" : "member"));
			const turn: Turn = { step: ctx.messages.filter((m) => m.role === "assistant").length, seen: transcript(ctx), ctx };
			Object.defineProperty(turn, "made", { enumerable: true, get: () => lazy().made });
			Object.defineProperty(turn, "lastResults", { enumerable: true, get: () => lazy().lastResults });
			return p(turn);
		}),
	);
	return {
		rt,
		authority: rt.getModel(provider, "authority")!,
		worker: rt.getModel(provider, "worker")!,
		manager: rt.getModel(provider, "manager")!,
		member: rt.getModel(provider, "member")!,
		calls,
	};
}

export async function runTrial(
	policies: Record<string, Policy>,
	opts: {
		mode?: Mode;
		/** LEGACY (base-0 forum and the comparison modes until rulebook.ts is deleted at integration). */
		rulebook?: Partial<Omit<Rulebook, "budget">> & { budget?: Partial<Rulebook["budget"]> };
		/** Forum v2: rulebook overrides as `--set` takes them, e.g. `{ "forum.team.min": 0 }` (R-25). */
		set?: { readonly [sectionKey: string]: RuleValue };
		/** Forum v2: rule modes as `--rule-mode` takes them, e.g. `{ all: "describe_only" }` (K-7a). */
		ruleModes?: { readonly [ruleKeyOrAll: string]: "enforce" | "describe_only" };
		repo?: string;
		extra?: Partial<RuntimeOptions>;
		cost?: { input: number; output: number; cacheRead: number; cacheWrite: number };
		onRuntime?: (runtime: ForumRuntime) => void;
	} = {},
) {
	const { rt, authority, worker, manager, member, calls } = await scriptedRuntime(policies, opts.cost);
	const repo = opts.repo ?? gitRepo();
	const outDir = tempDir("decorum-out-");
	// Tests of other behaviour run without base-0's minimum team (3 workers); the minimum has its own tests.
	const rulebook: Rulebook = { ...BASE_RULEBOOK, ...opts.rulebook, budget: { ...BASE_RULEBOOK.budget, min_workers_total: 0, ...opts.rulebook?.budget } };
	// Forum v2 fields (`set`, `ruleModes`, `managerModel`/`memberModel`; src/faux.ts scriptedRuntimeOptions names the
	// same seam) ride along untyped until trial.ts declares them; an unknown field is ignored.
	const v2 = {
		set: Object.entries(opts.set ?? {}).map(([k, v]) => `${k}=${v === null || typeof v !== "object" ? String(v) : JSON.stringify(v)}`),
		ruleModes: Object.entries(opts.ruleModes ?? {}).map(([k, m]) => `${k}=${m}`),
		managerModel: manager,
		memberModel: member,
		managerThinking: "off",
		memberThinking: "off",
	};
	const runtime = new ForumRuntime({
		...v2,
		instruction: "Do the task.",
		repo,
		outDir,
		mode: opts.mode ?? "forum",
		rulebook,
		versionDir: testVersionDir(),
		modelRuntime: rt,
		authorityModel: authority,
		workerModel: worker,
		authorityThinking: "off",
		workerThinking: "off",
		workDir: tempDir("decorum-work-"),
		log: () => undefined,
		...opts.extra,
	} as RuntimeOptions);
	// a test that watches the trial from inside gets the runtime before it runs
	opts.onRuntime?.(runtime);
	const summary = await runtime.run();
	return { summary, repo, outDir, runtime, calls };
}

// ---------------------------------------------------------------------------------------------------------
// Forum v2 scripted trials (testing.ts runScriptedTrial): plan and script builders for the M4 tests
// ---------------------------------------------------------------------------------------------------------

/** A task of a `submit_plan` call; ids are K1, K2, ... in list order (P-2). */
export function planTask(owner: string | null, extra: { [field: string]: JsonValue } = {}): { [field: string]: JsonValue } {
	return { title: `Task of ${owner ?? "nobody"}`, goal: "Do the scripted work.", instructions: "Follow your script.", ...(owner !== null ? { owner } : {}), collaborators: [], depends_on: [], files: [], labels: [], ...extra };
}

/** A `submit_plan` input: tasks, a team (names, or entries), threads (T1 is the auto-opened general thread, so these are T2, T3, ...). */
export function plan(tasks: JsonValue[], team: (string | { [field: string]: JsonValue })[], threads: JsonValue[] = []): { [field: string]: JsonValue } {
	return { tasks, team: team.map((m) => (typeof m === "string" ? { name: m } : m)), threads };
}

/** A `work` thread for the given tasks. */
export const workThread = (...tasks: string[]): JsonValue => ({ type: "work", title: `Work on ${tasks.join(", ")}`, goal: "Discuss the work.", tasks });

/**
 * The manager of a scripted trial: `before` actions (one per step), then `submit_plan` (when given), approving
 * every request it is asked to decide, waiting (alternating `wait` and `list_tasks`) until the tasks of `settle`
 * (default: every planned task) are closed, cancelled or stalled or `waitsMax` waits are spent, then `after`
 * actions (each made once), then it ends.
 */
export function managerScript(o: { before?: ScriptAction[]; plan?: { [field: string]: JsonValue }; settle?: readonly string[]; after?: ScriptAction[]; waitsMax?: number } = {}): AgentScript {
	const before = o.before ?? [];
	const nTasks = Array.isArray(o.plan?.tasks) ? (o.plan.tasks as JsonValue[]).length : 0;
	const settle = o.settle ?? Array.from({ length: nTasks }, (_, i) => `K${i + 1}`);
	return (t) => {
		if (t.step < before.length) return before[t.step]!;
		if (o.plan !== undefined && !hasMade(t, "submit_plan")) return testingCall("submit_plan", o.plan);
		const requests = undecidedRequests(t);
		if (requests.length > 0) return testingCalls(...requests.map((id) => ({ tool: "decide", input: { request: id, decision: "approve" } })));
		const waits = t.made.filter((c) => c.tool === "wait").length;
		const planRefused = t.lastResults.some((r) => r.tool === "submit_plan" && r.isError);
		if (o.plan === undefined || planRefused || settled(t.seen, settle) || waits >= (o.waitsMax ?? 12)) {
			for (const a of o.after ?? []) {
				if (!("calls" in a)) return a;
				if (!a.calls.every((c) => t.made.some((m) => m.tool === c.tool && JSON.stringify(m.input) === JSON.stringify(c.input)))) return a;
			}
			return testingSay("Done.");
		}
		return t.made.at(-1)?.tool === "wait" ? testingCall("list_tasks") : testingCall("wait", { timeout_sec: 30 });
	};
}

/**
 * A member of a scripted trial: on each brief, the first of `actions(task, turn)` it has not made yet (a call is made
 * when the agent made one with the same tool and input), then `close_task` with evidence (unless `close` is false),
 * then it ends its turn. Stateless: progress is read from the calls it has made (ScriptTurn.made).
 */
export function memberScript(actions: (task: string, t: ScriptTurn) => ScriptedCall[] = () => [], close = true): AgentScript {
	return (t) => {
		const brief = currentBrief(t.seen);
		if (brief === null) return testingSay("I have no task yet.");
		const { task } = brief;
		const next = actions(task, t).find((c) => !t.made.some((m) => m.tool === c.tool && JSON.stringify(m.input) === JSON.stringify(c.input)));
		if (next !== undefined) return testingCall(next.tool, next.input);
		if (close && !hasMade(t, "close_task", (i) => i.task === task))
			return testingCall("close_task", { task, summary: `Closed ${task}.`, evidence: `$ echo ${task}\n${task} checked by the scripted member` });
		return testingSay(`Done with ${task}.`);
	};
}
