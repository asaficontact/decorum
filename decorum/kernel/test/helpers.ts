// Test helpers: a scratch git repo, and scripted agents on pi's faux provider, one policy per agent name.
// Agents are identified as src/faux.ts identifies them (W4.18): a forum agent by the TP-10 marker line of its system
// prompt (name and role), the comparison modes' agents by their fixed fallbacks (an EvoMAS coding agent by its
// worktree, a reader by the reports it holds, else "single").

import { execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import type { AssistantMessage, Context } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";
import type { RuleValue } from "../src/api.ts";
import { identifyAgent, transcript, turnOf } from "../src/faux.ts";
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
			const turn = turnOf(ctx, who, who === "manager" ? "manager" : "member");
			return p({ step: turn.step, seen: transcript(ctx), ctx, made: turn.made, lastResults: turn.lastResults });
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
