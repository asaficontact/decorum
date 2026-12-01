// Golden-trace harness: runs one trial in this process, on pi's faux provider, and captures everything the golden
// needs. The provider is wrapped (never src/) so that every model call is recorded (the agent's system prompt and the
// messages delivered to it since it last spoke) and, for the determinism test, delayed by a seeded 0 to 20 ms jitter.
//
// Two kinds of trial: `--faux smoke` (src/faux.ts's scripted agents, built exactly as src/main.ts builds them) and
// scripted scenarios (one policy per agent name, as test/helpers.ts's runTrial runs them).

import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, realpathSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { createAssistantMessageEventStream, fauxProvider } from "@earendil-works/pi-ai";
import type { AssistantMessageEventStream, Context, Provider } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";
import { registerFaux } from "../../src/faux.ts";
import type { LegacyEvent as ForumEvent } from "../../src/modes/legacy_trace.ts";
import { resolveModel } from "../../src/models.ts";
import { AGENT_MARKER_RE } from "../../src/constants.ts";
import type { Rulebook } from "../../src/rulebook.ts";
import { BASE_RULEBOOK } from "../../src/rulebook.ts";
import type { CommitPolicy, Mode, RuntimeOptions, Summary } from "../../src/trial.ts";
import { ForumRuntime } from "../../src/trial.ts";
import type { Policy } from "../helpers.ts";
import { BASE_DIR, gitRepo, say, tempDir } from "../helpers.ts";
import "../isolate-git.ts";
import { ManualScheduler } from "../../src/scheduler.ts";

/** One message as the model received it: a user message, or the result of one of the agent's tool calls. */
export interface Delivered {
	role: "user" | "tool";
	tool?: string;
	error?: boolean;
	text: string;
}

/** One model call: which session made it, its system prompt, and what was delivered since the agent last spoke. */
export interface RawCall {
	session: string | null;
	model: string;
	system: string;
	delivered: Delivered[];
}

/** Everything one trial left behind, before normalisation. */
export interface Capture {
	mode: Mode;
	events: ForumEvent[];
	summary: Summary;
	calls: RawCall[];
	/** The repository's files after the trial (tracked and untracked, not ignored), sorted. */
	tree: string[];
	/** Paths the normaliser replaces with placeholders, longest first: name -> path. */
	roots: Record<string, string>;
}

/** A seeded 0..max ms jitter per model call (mulberry32), or none. */
export type Jitter = (() => number) | null;

export function seededJitter(seed: number, maxMs = 20): Jitter {
	let a = seed >>> 0;
	return () => {
		a = (a + 0x6d2b79f5) >>> 0;
		let t = a;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		const r = ((t ^ (t >>> 14)) >>> 0) / 4294967296;
		return Math.floor(r * (maxMs + 1));
	};
}

function textOf(content: unknown): string {
	if (typeof content === "string") return content;
	if (!Array.isArray(content)) return "";
	return content.map((c: { type?: string; text?: string }) => (c && c.type === "text" ? (c.text ?? "") : c?.type ? `[${c.type}]` : "")).join("\n");
}

/** What the model was sent since the agent's last assistant message (on the first call: everything). */
function deliveredOf(ctx: Context): Delivered[] {
	const msgs = ctx.messages;
	let i = msgs.length;
	while (i > 0 && msgs[i - 1]!.role !== "assistant") i--;
	return msgs.slice(i).map((m) => {
		if (m.role === "toolResult") {
			const r = m as unknown as { toolName: string; isError?: boolean; content: unknown };
			return { role: "tool" as const, tool: r.toolName, ...(r.isError ? { error: true } : {}), text: textOf(r.content) };
		}
		return { role: "user" as const, text: textOf((m as { content: unknown }).content) };
	});
}

/** Wrap a provider: record each call, and delay its answer by the jitter. */
function instrument(provider: Provider, calls: RawCall[], jitter: Jitter): Provider {
	const p = provider as unknown as Record<string, (model: { provider: string; id: string }, ctx: Context, opts?: { sessionId?: string }) => AssistantMessageEventStream>;
	for (const k of ["stream", "streamSimple"]) {
		const inner = p[k]!;
		p[k] = (model, ctx, opts) => {
			calls.push({ session: opts?.sessionId ?? null, model: `${model.provider}/${model.id}`, system: String(ctx.systemPrompt ?? ""), delivered: deliveredOf(ctx) });
			const delay = jitter ? jitter() : 0;
			if (!delay) return inner(model, ctx, opts);
			const out = createAssistantMessageEventStream();
			setTimeout(async () => {
				const s = inner(model, ctx, opts);
				for await (const ev of s) out.push(ev);
				out.end(await s.result());
			}, delay);
			return out;
		};
	}
	return provider;
}

export function treeOf(repo: string): string[] {
	const out = execFileSync("git", ["ls-files", "--cached", "--others", "--exclude-standard", "-z"], { cwd: repo, encoding: "utf8" });
	return [...new Set(out.split("\0").filter(Boolean))].sort();
}

export function readEvents(outDir: string): ForumEvent[] {
	const f = join(outDir, "forum.jsonl");
	if (!existsSync(f)) return [];
	return readFileSync(f, "utf8")
		.split("\n")
		.filter((l) => l.trim())
		.map((l) => JSON.parse(l) as ForumEvent);
}

/** The pi package's own directory: its docs paths appear in every system prompt. */
function piRoot(): string {
	const entry = import.meta.resolve("@earendil-works/pi-coding-agent");
	let dir = dirname(new URL(entry).pathname);
	while (!existsSync(join(dir, "package.json"))) dir = dirname(dir);
	return dir;
}

export function rootsOf(dirs: Record<string, string>): Record<string, string> {
	const roots: Record<string, string> = {};
	const add = (name: string, p: string) => {
		roots[name] = p;
		try {
			const real = realpathSync(p);
			if (real !== p) roots[`${name}~real`] = real;
		} catch {
			/* gone */
		}
	};
	for (const [k, v] of Object.entries(dirs)) add(k, v);
	add("pi", piRoot());
	return roots;
}

async function capture(mode: Mode, runtime: ForumRuntime, dirs: { repo: string; out: string; work: string }, calls: RawCall[]): Promise<Capture> {
	const summary = await runtime.run();
	return { mode, events: readEvents(dirs.out), summary, calls, tree: treeOf(dirs.repo), roots: rootsOf(dirs) };
}

/** Remove a trial's scratch repository, output and work folders (never the pi package). */
export function disposeCapture(c: Capture): void {
	for (const k of ["repo", "out", "work"]) if (c.roots[k]) rmSync(c.roots[k]!, { recursive: true, force: true });
}

// ---------- `--faux smoke`, built as src/main.ts builds it ----------

export interface SmokeOptions {
	mode: Mode;
	instruction?: string;
	workers?: number;
	instanceId?: string;
	commitPolicy?: CommitPolicy;
	jitter?: Jitter;
}

export async function runSmoke(o: SmokeOptions): Promise<Capture> {
	const repo = gitRepo();
	const out = tempDir("decorum-out-");
	const work = tempDir("decorum-work-");
	const calls: RawCall[] = [];
	const prevTelemetry = process.env.PI_TELEMETRY;
	process.env.PI_TELEMETRY ??= "0";
	const modelRuntime = await ModelRuntime.create({ authPath: join(work, "pi-auth.json"), modelsPath: join(work, "pi-models.json") });
	// registerFaux only registers its provider; the provider is instrumented on the way in.
	registerFaux({ registerNativeProvider: (p: Provider) => modelRuntime.registerNativeProvider(instrument(p, calls, o.jitter ?? null)) } as unknown as ModelRuntime);
	if (prevTelemetry === undefined) delete process.env.PI_TELEMETRY;
	// forum mode: the scripted manager and members (faux/manager, faux/member); the comparison modes keep theirs
	const forum = o.mode === "forum";
	const authorityModel = await resolveModel(modelRuntime, forum ? "faux/manager" : "faux/authority");
	const workerModel = o.mode === "single" ? authorityModel : await resolveModel(modelRuntime, forum ? "faux/member" : "faux/worker");
	const runtime = new ForumRuntime({
		instruction: o.instruction ?? "Write smoke files.",
		repo,
		outDir: out,
		mode: o.mode,
		// forum mode loads v000-base (base-1) itself, as main.ts's `--version-dir v000-base`; the comparison modes get
		// base-0's rulebook, the one their pinned goldens recorded (main.ts gives them base-1's legacy view, which
		// differs only in name and description: golden.test.ts's CLI comparison ignores those two, Q-M4-23)
		...(forum ? {} : { rulebook: BASE_RULEBOOK }),
		versionDir: BASE_DIR,
		modelRuntime,
		authorityModel,
		workerModel,
		authorityThinking: "high",
		workerThinking: "high",
		workDir: work,
		commitPolicy: o.commitPolicy ?? "commit",
		wallClockSec: undefined,
		maxAuthorityWakes: undefined,
		agentsPerLayer: o.workers,
		instanceId: o.instanceId ?? "",
		aggregatorReserve: undefined,
		log: () => undefined,
	});
	return capture(o.mode, runtime, { repo, out, work }, calls);
}

// ---------- scripted scenarios, as test/helpers.ts's runTrial runs them ----------

function agentOf(ctx: Context): string {
	const sys = String(ctx.systemPrompt ?? "");
	// forum mode (from M4): the TP-10 marker; the comparison modes below, unchanged (their goldens are pinned)
	const m = AGENT_MARKER_RE.exec(sys);
	if (m) return m[1]!;
	const w = /worker "([a-z0-9-]+)"/.exec(sys);
	if (w) return w[1]!;
	if (sys.includes('You are "authority"')) return "authority";
	const v = /worktrees\/([a-z]+\d+)/.exec(sys);
	if (v) return v[1]!;
	const first = ctx.messages.slice(0, 1).map((m) => textOf((m as { content: unknown }).content)).join("\n");
	if (first.includes("Context from other agents:")) return "reader";
	return "single";
}

function seenOf(ctx: Context): string {
	return ctx.messages.map((m) => textOf((m as { content: unknown }).content)).join("\n");
}

export interface ScriptedOptions {
	mode?: Mode;
	/** The comparison modes' legacy rulebook (base-0's, with these changes). */
	rulebook?: Partial<Omit<Rulebook, "budget">> & { budget?: Partial<Rulebook["budget"]> };
	/** Forum mode: rulebook overrides of v000-base as `--set` takes them (default `forum.team.min=0`). */
	set?: readonly string[];
	/** Files of the scratch repository (default: README.md). */
	files?: Record<string, string>;
	/** Runtime options; a function receives the repository's path (for an instruction that names it). */
	extra?: Partial<RuntimeOptions> | ((repo: string) => Partial<RuntimeOptions>);
	jitter?: Jitter;
}

export async function runScripted(policies: Record<string, Policy>, o: ScriptedOptions = {}): Promise<Capture> {
	const cost = { input: 1, output: 2, cacheRead: 0.1, cacheWrite: 0 };
	const work = tempDir("decorum-work-");
	const rt = await ModelRuntime.create({ authPath: join(work, "auth.json"), modelsPath: join(work, "models.json") });
	const faux = fauxProvider({ provider: "faux", models: ["authority", "worker", "manager", "member"].map((id) => ({ id, cost })) });
	const calls: RawCall[] = [];
	rt.registerNativeProvider(instrument(faux.provider, calls, o.jitter ?? null));
	faux.setResponses(
		Array.from({ length: 2000 }, () => async (ctx: Context) => {
			const who = agentOf(ctx);
			const p = policies[who] ?? policies["*"];
			if (!p) return say(`(no policy for ${who})`);
			// `made` (the agent's tool calls so far) is read by the forum v2 scenarios only
			const made = ctx.messages.flatMap((m) => (m.role === "assistant" ? m.content.flatMap((b) => (b.type === "toolCall" ? [{ tool: b.name, input: (b.arguments ?? {}) as { [key: string]: unknown } }] : [])) : []));
			return p({ step: ctx.messages.filter((m) => m.role === "assistant").length, seen: seenOf(ctx), ctx, made });
		}),
	);
	const repo = gitRepo(o.files);
	const out = tempDir("decorum-out-");
	const rulebook: Rulebook = { ...BASE_RULEBOOK, ...o.rulebook, budget: { ...BASE_RULEBOOK.budget, min_workers_total: 0, ...o.rulebook?.budget } };
	const mode = o.mode ?? "forum";
	const extra = typeof o.extra === "function" ? o.extra(repo) : (o.extra ?? {});
	const forum = mode === "forum";
	const runtime = new ForumRuntime({
		instruction: "Do the task.",
		repo,
		outDir: out,
		mode,
		...(forum ? { set: [...(o.set ?? ["forum.team.min=0"])] } : { rulebook }),
		versionDir: BASE_DIR,
		modelRuntime: rt,
		authorityModel: rt.getModel("faux", forum ? "manager" : "authority")!,
		workerModel: rt.getModel("faux", forum ? "member" : "worker")!,
		authorityThinking: "off",
		workerThinking: "off",
		workDir: work,
		log: () => undefined,
		// Scripted scenarios decide from forum state, never from timing: no timer (wait timeout, wall clock) may fire,
		// however slow a loaded machine is. `--faux smoke` keeps the real timers, to match the CLI.
		scheduler: new ManualScheduler(),
		...extra,
	});
	return capture(mode, runtime, { repo, out, work }, calls);
}
