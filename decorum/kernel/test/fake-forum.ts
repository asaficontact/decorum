// Stream C's test harness for forum mode v2: a real ForumRuntime (plan, forum, members, tools, loops) whose ports to
// the modules other streams own in M4 are simple fakes: a scriptable hook bus (B), a trace log in memory (D), a
// default router and delivery (B), `wait` (B), and the summary (D). The version is the real v000-base folder and
// the templates are stream E's real renderers. Sessions are real pi sessions on the faux provider (runForum) or
// fake handles whose prompt never returns (driving the tools directly).

import { fauxProvider } from "@earendil-works/pi-ai";
import type { AssistantMessage, Context } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";
import { join } from "node:path";
import type { HookName, RoutedMessage, RuleValue } from "../src/api.ts";
import type { AgentHandle } from "../src/agents.ts";
import { AGENT_MARKER_RE, MANAGER, WAIT_MIN_SEC } from "../src/constants.ts";
import type { InboxItem } from "../src/delivery.ts";
import type { HookFields, Outcome, RecordAt } from "../src/hooks.ts";
import { inboxOf, liveMembers, memberStatusLine, wakeMember } from "../src/member_loop.ts";
import { renderDigest } from "../src/prompts.ts";
import { BASE_RULEBOOK } from "../src/rulebook.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import type { NewSchema2Event, Schema2Event } from "../src/trace.ts";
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

/** A hook bus whose decisions come from a test policy; it records every raise and probe. */
export class FakeBus implements ForumBus {
	readonly rules = [];
	readonly raised = new Set<HookName>();
	readonly decisions = [];
	readonly calls: BusCall[] = [];
	policy: FakePolicy = () => undefined;
	private seq = 0;
	private nRequests = 0;
	private readonly rt: () => FR;
	constructor(rt: () => FR) {
		this.rt = rt;
	}

	evaluate<H extends HookName>(hook: H, fields: HookFields<H>, probe = false): Outcome<H> {
		this.raised.add(hook);
		const event = { hook, seq: ++this.seq, at: new Date(this.rt().o.now()).toISOString(), ...fields, approved: null } as unknown as Outcome<H>["event"];
		const d = this.policy(hook, event as unknown as { [k: string]: unknown }, probe) ?? undefined;
		const base = { event, notifications: [], errors: [], alsoRefused: [], alsoDeferred: [] };
		if (d && (d.effect === "refuse" || d.effect === "defer")) return { ...base, effect: d.effect, rule: d.rule, reason: d.reason };
		return { ...base, effect: "allow", rule: null, reason: null };
	}
	record(o: Outcome, at: RecordAt): void {
		this.calls.push({ hook: o.event.hook, probe: false, fields: o.event as unknown as { [k: string]: unknown }, at });
		if (o.effect === "defer") {
			// stream B opens the request on a real defer; the fake records one so tools can name it
			const id = `R${++this.nRequests}`;
			const ev = o.event as unknown as { [k: string]: unknown };
			const { hook: _h, seq: _s, at: _a, approved: _ap, ...fields } = ev;
			this.rt().requests.all.set(id, {
				id,
				hook: o.event.hook,
				requester: o.event.actor.name,
				approver: MANAGER,
				rule: o.rule!,
				question: o.reason,
				state: "pending",
				opened_at: o.event.at,
				closed_at: null,
				note: null,
				task: o.event.task,
				thread: o.event.thread?.id ?? null,
				fields,
			});
		}
	}
	raise<H extends HookName>(hook: H, fields: HookFields<H>, at: RecordAt): Outcome<H> {
		const o = this.evaluate(hook, fields);
		this.record(o, at);
		return o;
	}
	probe<H extends HookName>(hook: H, fields: HookFields<H>): Outcome<H> {
		const o = this.evaluate(hook, fields, true);
		this.calls.push({ hook, probe: true, fields: o.event as unknown as { [k: string]: unknown }, at: null });
		return o;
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

/** Every routed message and direct delivery, for assertions. */
export interface Deliveries {
	routed: Array<{ msg: RoutedMessage; to: string[] }>;
	delivered: Array<{ to: string; line: string; kind: string }>;
}

function lineOf(rt: FR, msg: RoutedMessage, ev: Schema2Event): string {
	const e = ev as unknown as { [k: string]: unknown };
	switch (msg.kind) {
		case "post": {
			const p = e.post as { thread: string; author: string; text: string };
			return `[${p.thread}] ${p.author}: ${p.text}`;
		}
		case "task_closed":
			return `[${msg.task}] closed by ${msg.by}: ${String(e.summary)}`;
		case "task_stalled":
			return `[${msg.task}] ${String(e.member)} stopped without closing it: ${String(e.last_text)}`;
		case "task_assigned":
			return `[${msg.task}] assigned to you by ${msg.by}`;
		case "task_reopened":
			return `[${msg.task}] reopened by ${msg.by}: ${String(e.reason)}`;
		case "task_cancelled":
			return `[${msg.task}] cancelled by ${msg.by}: ${String(e.reason)}`;
		case "thread_closed":
			return `[${msg.thread}] closed by ${msg.by}: ${rt.forum.thread(msg.thread).closingSummary ?? ""}`;
	}
}

/** F-25's default routing, simplified (everything delivered): enough to drive the lifecycle. */
function recipients(rt: FR, msg: RoutedMessage, ev: Schema2Event): string[] {
	const e = ev as unknown as { [k: string]: unknown };
	switch (msg.kind) {
		case "post": {
			const t = rt.forum.thread(msg.thread);
			const named = msg.post.mentions.filter((m) => m === MANAGER || rt.members.has(m));
			return [...new Set([...t.participants, ...named])].filter((x) => x !== msg.post.author);
		}
		case "task_closed":
		case "task_stalled":
			return [MANAGER].filter((x) => x !== msg.by);
		case "task_assigned":
			return [String(e.assignee)].filter((x) => x !== msg.by);
		case "task_reopened":
		case "task_cancelled": {
			const t = rt.plan.task(msg.task);
			return [...new Set([t.owner, ...t.collaborators].filter((x): x is string => !!x))].filter((x) => x !== msg.by);
		}
		case "thread_closed":
			return rt.forum.thread(msg.thread).participants.filter((x) => x !== msg.by);
	}
}

export function fakeDelivery(log: Deliveries): Pick<ForumPorts, "routeMessage" | "deliverTo" | "queueTo" | "wait" | "wakeManager"> {
	const deliverTo: ForumPorts["deliverTo"] = (rt, name, item) => {
		log.delivered.push({ to: name, line: item.line, kind: item.kind });
		if (rt.stopped) return;
		const rec = rt.members.get(name);
		const h = rt.agents.get(name);
		if (!h) {
			if (rec) (rec.held ??= []).push(item); // invariant 9: held until the session exists
			return;
		}
		inboxOf(h).push(item);
		if (h.waiting) {
			const r = h.waiting;
			h.waiting = null;
			r([]);
			return;
		}
		if (h.running) return; // read when its turn ends
		if (name === MANAGER) rt.authorityWake?.();
		else if (!h.loop) wakeMember(rt, name, item.kind);
	};
	return {
		routeMessage: (rt, msg, ev) => {
			const to = recipients(rt, msg, ev);
			log.routed.push({ msg, to });
			const line = lineOf(rt, msg, ev);
			for (const r of to) {
				const item = { seq: ev.seq, kind: ev.kind, line, event: ev };
				// F-25: a peer's post is queued for an idle member that is not mentioned
				const rec = rt.members.get(r);
				const idle = rec !== undefined && rec.state !== "working" && rec.state !== "waiting";
				if (msg.kind === "post" && idle && !msg.post.mentions.includes(r) && msg.post.author !== MANAGER && msg.post.author !== rt.forum.thread(msg.thread).owner) {
					log.delivered.push({ to: r, line, kind: `queued:${ev.kind}` });
					const h = rt.agents.get(r);
					if (h) inboxOf(h).push(item);
					else (rec.held ??= []).push(item);
				} else deliverTo(rt, r, item);
			}
		},
		deliverTo,
		queueTo: (rt, name, item) => {
			const h = rt.agents.get(name);
			if (h) inboxOf(h).push(item);
			else {
				const rec = rt.members.get(name);
				if (rec) (rec.held ??= []).push(item);
			}
		},
		wait: (rt, agent, timeoutSec, signal) => {
			const a = rt.agents.get(agent)!;
			const drain = () => renderDigest({ lines: inboxOf(a).splice(0).map((i: InboxItem) => i.line), status: agent === MANAGER ? memberStatusLine(rt) : null });
			if (inboxOf(a).length) return Promise.resolve(drain());
			if (agent === MANAGER && liveMembers(rt) === 0) return Promise.resolve(`No member is working, so no message will arrive. ${memberStatusLine(rt)}`);
			if (rt.stopped) return Promise.resolve(`The trial is stopping: ${rt.stopReason}`);
			return new Promise((resolve) => {
				const done = (out: string) => {
					rt.scheduler.clearTimeout(timer);
					a.waiting = null;
					resolve(out);
				};
				const timer = rt.scheduler.setTimeout(() => done(`No forum message in ${timeoutSec} s. ${memberStatusLine(rt)}`), Math.max(WAIT_MIN_SEC, timeoutSec) * 1000);
				a.waiting = () => done(inboxOf(a).length ? drain() : `No member is working. ${memberStatusLine(rt)}`);
				signal?.addEventListener("abort", () => done("Stopped while waiting."), { once: true });
			});
		},
		wakeManager: (rt) => {
			const m = rt.agents.get(MANAGER);
			if (m?.waiting) {
				const r = m.waiting;
				m.waiting = null;
				r([]);
			}
			rt.authorityWake?.();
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
		makeBus: () => bus,
		makeTrace: (r) => (trace = new FakeTrace({ now: () => new Date(r.o.now()) })),
		...fakeDelivery(deliveries),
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
