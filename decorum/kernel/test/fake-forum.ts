// Stream C's test harness for forum mode v2: a real ForumRuntime (plan, forum, members, tools, loops) on stream B's
// real delivery and requests and stream E's real templates, over the real v000-base folder, with a scriptable hook bus
// (FakeBus: the tests pin the kernel's side of each hook, not a rule's decision), an in-memory trace, and a summary
// stub. Sessions are real pi sessions on the faux provider (runForum) or fake handles whose prompt never returns
// (driving the tools directly).

import { fauxProvider } from "@earendil-works/pi-ai";
import type { AssistantMessage, Context } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";
import { join } from "node:path";
import type { HookName, RoutedMessage, RuleValue } from "../src/api.ts";
import type { AgentHandle } from "../src/agents.ts";
import { AGENT_MARKER_RE, MANAGER } from "../src/constants.ts";
import type { Approval, Routing } from "../src/api.ts";
import { defaultRouting, deliverTo, routeMessage } from "../src/delivery.ts";
import type { HookFields, Outcome, RecordAt } from "../src/hooks.ts";
import { forumHookHost } from "../src/hooks.ts";
import { BASE_RULEBOOK } from "../src/rulebook.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import type { Schema2Event } from "../src/trace.ts";
import { TraceLog } from "../src/trace.ts";
import type { ForumBus, ForumPorts, ForumRuntime as FR } from "../src/trial.ts";
import { ForumRuntime, versionFromFolder } from "../src/trial.ts";
import type { Policy } from "./helpers.ts";
import { gitRepo, say, tempDir } from "./helpers.ts";

export const V_BASE = join(import.meta.dirname, "..", "..", "versions", "v000-base");

/** A hook decision a test script returns: refuse or defer (anything else is allow). */
export type FakeDecision = { readonly effect: "refuse" | "defer"; readonly rule: string; readonly reason: string } | undefined | void;
export type FakePolicy = (hook: HookName, event: { readonly [k: string]: unknown }, probe: boolean) => FakeDecision;

export interface BusCall {
	readonly hook: HookName;
	readonly probe: boolean;
	readonly fields: { readonly [k: string]: unknown };
	readonly at: RecordAt | null;
}

/**
 * A hook bus whose decisions come from a test policy (stream B's real HookBus decides from rules; these tests pin the
 * kernel's side of each hook). It records every raise and probe; a recorded defer opens a real request (requests.ts),
 * so `decide` and expiry run B's machinery, and the approved re-raise is allowed unless the policy refuses it.
 */
export class FakeBus {
	readonly rules = [];
	readonly raised = new Set<HookName>();
	readonly decisions = [];
	readonly observers = [];
	readonly calls: BusCall[] = [];
	policy: FakePolicy = () => undefined;
	private seq = 0;
	private readonly rt: () => FR;
	constructor(rt: () => FR) {
		this.rt = rt;
	}
	observe(): () => void {
		return () => undefined;
	}
	isDescribeOnly(): boolean {
		return false;
	}
	evaluate<H extends HookName>(hook: H, fields: HookFields<H>, opts: { readonly approved?: Approval | null; readonly probe?: boolean } = {}): Outcome<H> {
		this.raised.add(hook);
		const approved = opts.approved ?? null;
		const event = { hook, seq: ++this.seq, at: new Date(this.rt().o.now()).toISOString(), ...fields, approved } as unknown as Outcome<H>["event"];
		let d = this.policy(hook, event as unknown as { [k: string]: unknown }, opts.probe === true) ?? undefined;
		if (d && d.effect === "defer" && approved !== null) d = undefined; // F-19: a defer is ignored on the re-raise
		const base = { event, notifications: [], errors: [], alsoRefused: [], alsoDeferred: [], handlers: [], probe: opts.probe === true, request: null };
		if (d && (d.effect === "refuse" || d.effect === "defer")) return { ...base, effect: d.effect, rule: d.rule, reason: d.reason, value: null };
		return { ...base, effect: "allow", rule: null, reason: null, value: null };
	}
	record<H extends HookName>(o: Outcome<H>, at: RecordAt): Outcome<H> {
		this.calls.push({ hook: o.event.hook, probe: false, fields: o.event as unknown as { [k: string]: unknown }, at });
		if (o.effect !== "defer") return o;
		const ev = o.event as unknown as { [k: string]: unknown };
		const { hook: _h, seq: _s, at: _a, approved: _ap, actor, thread, task, ...fields } = ev;
		const t = thread as { id: string; type: string } | null;
		const r = this.rt().requests.open(
			{
				hook: o.event.hook,
				requester: o.event.actor.name,
				approver: MANAGER,
				rule: o.rule!,
				question: o.reason,
				opened_at: o.event.at,
				task: (task as string | null) ?? null,
				thread: t?.id ?? null,
				thread_type: t?.type ?? null,
				actor: actor as Outcome["event"]["actor"],
				fields,
				at: { agent: at.agent, tool: at.tool, toolCallId: at.toolCallId ?? null },
			},
			at.request,
		);
		return { ...o, request: r.id };
	}
	raise<H extends HookName>(hook: H, fields: HookFields<H>, at: RecordAt, opts: { readonly approved?: Approval | null } = {}): Outcome<H> {
		return this.record(this.evaluate(hook, fields, { approved: opts.approved ?? null }), at);
	}
	probe<H extends HookName>(hook: H, fields: HookFields<H>): Outcome<H> {
		const o = this.evaluate(hook, fields, { probe: true });
		this.calls.push({ hook, probe: true, fields: o.event as unknown as { [k: string]: unknown }, at: null });
		return o;
	}
	promote<H extends HookName>(p: Outcome<H>, at: RecordAt): Outcome<H> {
		return this.record({ ...p, probe: false }, at);
	}
	route(_msg: RoutedMessage, _fields: unknown, routing: Routing): Routing {
		return routing;
	}
	/** Real raises of a hook, in order. */
	real(hook: HookName): BusCall[] {
		return this.calls.filter((c) => c.hook === hook && !c.probe);
	}
}

/** stream D's TraceLog in memory, with lookups for assertions. */
export class FakeTrace extends TraceLog {
	kinds(): string[] {
		return this.events.map((e) => e.kind);
	}
	// eslint-disable-next-line @typescript-eslint/no-explicit-any
	of(kind: Schema2Event["kind"]): any[] {
		return this.events.filter((e) => e.kind === kind);
	}
}

/** Every routed message (with B's default recipients) and every direct delivery through the port, for assertions. */
export interface Deliveries {
	routed: Array<{ msg: RoutedMessage; to: string[] }>;
	delivered: Array<{ to: string; line: string; kind: string }>;
}

/** Stream B's real delivery, logged. */
export function loggedDelivery(log: Deliveries): Pick<ForumPorts, "routeMessage" | "deliverTo"> {
	return {
		routeMessage: (rt, msg, ev) => {
			const r = defaultRouting(rt, msg, ev);
			log.routed.push({ msg, to: [...r.deliver, ...r.queue] });
			routeMessage(rt, msg, ev);
		},
		deliverTo: (rt, name, item) => {
			log.delivered.push({ to: name, line: item.line, kind: item.kind });
			deliverTo(rt, name, item);
		},
	};
}

/** A pi session stand-in whose prompt never returns (tests that drive tools directly). */
export function idleHandle(name: string, role: string, cwd: string): AgentHandle {
	const session = {
		prompt: () => new Promise<void>(() => undefined),
		steer: async () => undefined,
		clearQueue: () => ({ steering: [], followUp: [] }),
		abort: async () => undefined,
		dispose: () => undefined,
		sessionFile: undefined,
	};
	return {
		name, role, session: session as unknown as AgentHandle["session"], model: "fake/model", thinking: "off", cwd, running: false, waiting: null, inbox: [], finished: false, loop: null, nudges: 0,
		usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, costUsd: 0, llmCalls: 0, compactions: 0 }, errors: [], lastText: "", answer: "", cutShort: false, steered: [], systemPromptSha256: null,
	};
}

export interface Harness {
	rt: ForumRuntime;
	bus: FakeBus;
	trace: FakeTrace;
	deliveries: Deliveries;
	summaries: unknown[];
}

export interface HarnessOptions {
	/** forum-level rulebook overrides (kernel options included), e.g. { "team.spawn": "upfront" }. */
	forum?: { [key: string]: RuleValue };
	/** Real pi sessions on the faux provider, one policy per agent name (from the TP-10 marker). Default: idle handles. */
	policies?: Record<string, Policy>;
	repo?: string;
	wallClockSec?: number;
	ports?: Partial<ForumPorts>;
	manual?: boolean;
}

/** A forum-mode runtime over v000-base with fake ports (see the file comment). */
export async function harness(opts: HarnessOptions = {}): Promise<Harness> {
	const deliveries: Deliveries = { routed: [], delivered: [] };
	const summaries: unknown[] = [];
	let rt!: ForumRuntime;
	const bus = new FakeBus(() => rt);
	let trace!: FakeTrace;
	const scheduler = opts.manual === false ? undefined : new ManualScheduler(Date.UTC(2026, 11, 2, 12));
	let models: { rt: ModelRuntime; manager: any; member: any } | null = null;
	if (opts.policies) models = await markerRuntime(opts.policies);
	const repo = opts.repo ?? gitRepo();
	const ports: Partial<ForumPorts> = {
		loadVersion: (dir) => {
			const v = versionFromFolder(dir);
			return { ...v, rulebook: { ...v.rulebook, forum: { ...v.rulebook.forum, ...opts.forum } } };
		},
		makeBus: (r) => {
			forumHookHost(r); // binds the trial's requests (requests.ts) to the kernel host
			return bus as unknown as ForumBus;
		},
		makeTrace: (r) => (trace = new FakeTrace({ now: () => new Date(r.o.now()) })),
		...loggedDelivery(deliveries),
		buildSummary: (r, x) => {
			const s = { end_reason: x.endReason, members: x.members, plan: { revision: r.plan.revision, tasks: r.plan.traceTasks() }, cost_usd: 0 };
			summaries.push(s);
			return s;
		},
		...(models ? {} : { createAgent: async (r: FR, spec: { name: string; role: string; cwd: string }) => {
			const h = idleHandle(spec.name, spec.role, spec.cwd);
			r.agents.set(spec.name, h);
			return h;
		} }),
		...opts.ports,
	} as Partial<ForumPorts>;
	rt = new ForumRuntime({
		instruction: "Do the task.",
		repo,
		outDir: tempDir("decorum-out-"),
		mode: "forum",
		rulebook: BASE_RULEBOOK,
		versionDir: V_BASE,
		modelRuntime: (models?.rt ?? null) as unknown as ModelRuntime,
		authorityModel: models?.manager ?? ({ provider: "fake", id: "manager" } as never),
		workerModel: models?.member ?? ({ provider: "fake", id: "member" } as never),
		authorityThinking: "off",
		workerThinking: "off",
		workDir: tempDir("decorum-work-"),
		wallClockSec: opts.wallClockSec ?? 600,
		log: () => undefined,
		ports,
		...(scheduler ? { scheduler } : {}),
	});
	return { rt, bus, trace, deliveries, summaries };
}

/** Registers the manager's agent handle (an idle stand-in) so tools that wake or read it work without a trial. */
export function addManager(rt: ForumRuntime): AgentHandle {
	const h = idleHandle(MANAGER, "manager", rt.o.repo);
	rt.agents.set(MANAGER, h);
	return h;
}

/** Waits for the trial's action queue (spawns) to drain. */
export async function settle(rt: ForumRuntime): Promise<void> {
	for (let i = 0; i < 5; i++) {
		await rt.assignLock;
		await new Promise((r) => setImmediate(r));
	}
}

let nProviders = 0;

function seenOf(ctx: Context): string {
	return ctx.messages.map((m) => (typeof m.content === "string" ? m.content : m.content.map((c) => ("text" in c ? c.text : "")).join("\n"))).join("\n");
}

/** A faux model runtime that answers each agent (named by its TP-10 marker) with its own policy. */
export async function markerRuntime(policies: Record<string, Policy>) {
	const provider = `cfaux${++nProviders}`;
	const rt = await ModelRuntime.create({ authPath: join(tempDir(), "auth.json"), modelsPath: join(tempDir(), "models.json") });
	const cost = { input: 0.001, output: 0.002, cacheRead: 0, cacheWrite: 0 };
	const faux = fauxProvider({ provider, models: [{ id: "manager", cost }, { id: "member", cost }] });
	rt.registerNativeProvider(faux.provider);
	faux.setResponses(
		Array.from({ length: 3000 }, () => async (ctx: Context): Promise<AssistantMessage> => {
			const who = AGENT_MARKER_RE.exec(String(ctx.systemPrompt ?? ""))?.[1] ?? "?";
			const p = policies[who] ?? policies["*"];
			if (!p) return say(`(no policy for ${who})`);
			return p({ step: ctx.messages.filter((m) => m.role === "assistant").length, seen: seenOf(ctx), ctx });
		}),
	);
	return { rt, manager: rt.getModel(provider, "manager")!, member: rt.getModel(provider, "member")! };
}
