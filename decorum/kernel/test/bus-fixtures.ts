// Test fixtures for the hook bus, delivery and requests (stream B, M4): a fake forum runtime with exactly the
// fields hooks.ts, delivery.ts and requests.ts read, a recording trace, a plan and forum held as plain data, and
// rules written inline (loaded through the sandbox from source text). Not a test file itself (no `.test.ts`).

import { join } from "node:path";
import type { MemberState, RuleValue, RulebookView, TaskState, ThreadTypeValues } from "../src/api.ts";
import { MANAGER } from "../src/constants.ts";
import { forumHookHost, HookBus } from "../src/hooks.ts";
import type { MemberRecord } from "../src/member_loop.ts";
import type { RuleModes } from "../src/registry.ts";
import { ENFORCE_ALL } from "../src/registry.ts";
import { Requests } from "../src/requests.ts";
import { loadRuleFile, loadRuleSource, type SandboxRule } from "../src/sandbox.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import type { NewSchema2Event, Schema2Event, TrialStats } from "../src/trace.ts";
import { emptyStats, foldDiffs } from "../src/trace.ts";
import { eventProblems } from "./trace-validate.ts";
import type { ForumRuntime } from "../src/trial.ts";

export const START_MS = Date.parse("2026-12-02T10:00:00.000Z");
export const BASE_RULES = join(import.meta.dirname, "..", "..", "versions", "v000-base", "rules");
export const baseRule = (key: string): SandboxRule => loadRuleFile(join(BASE_RULES, `${key}.ts`));

/**
 * A rule from source: `on` is the text of the handlers object, e.g. `{ "tool.call": (e, s, v) => refuse("no") }`.
 * The factory receives `{ allow, refuse, defer, notify, route }`.
 */
export function rule(key: string, on: string, opts: { scope?: string[]; values?: string[]; dflt?: unknown; spec?: unknown } = {}): SandboxRule {
	const values = opts.values ?? ["on", "off"];
	const describe = opts.spec === undefined ? JSON.stringify(Object.fromEntries(values.map((v) => [v, `Rule ${key}: ${v}.`]))) : `(v) => "Rule ${key}."`;
	const text = `import type { RuleFactory } from "../src/api.ts";
const rule: RuleFactory = ({ allow, refuse, defer, notify, route }) => ({
  key: ${JSON.stringify(key)},
  scope: ${JSON.stringify(opts.scope ?? ["forum"])},
  enforcement: "prevented",
  value: ${JSON.stringify(opts.spec ?? { kind: "enum", values })},
  default: ${JSON.stringify(opts.dflt ?? values[0])},
  describe: ${describe},
  on: ${on},
});
export default rule;
`;
	return loadRuleSource(text, null);
}

/** The schema 2 event(s) whose `kind` can be K (some members carry two kinds). */
export type OfKind<K> = Schema2Event extends infer E ? (E extends { kind: infer EK } ? (K extends EK ? E & { kind: K } : never) : never) : never;

/** A trace that numbers events like TraceLog (stream D's is a stub until it lands). */
export class FakeTrace {
	readonly events: Schema2Event[] = [];
	private readonly now: () => number;
	constructor(now: () => number) {
		this.now = now;
	}
	emit<E extends NewSchema2Event>(ev: E): E & { seq: number; at: string } {
		const full = { seq: this.events.length + 1, at: new Date(this.now()).toISOString(), ...ev } as unknown as E & { seq: number; at: string };
		this.events.push(full as unknown as Schema2Event);
		return full;
	}
	subscribe(): () => void {
		return () => {};
	}
	kinds(): string[] {
		return this.events.map((e) => e.kind);
	}
	of<K extends Schema2Event["kind"]>(kind: K): Array<OfKind<K>> {
		return this.events.filter((e) => e.kind === kind) as Array<OfKind<K>>;
	}
}

export interface FakeTask {
	id: string;
	title: string;
	owner: string | null;
	collaborators: string[];
	depends_on: string[];
	files: string[];
	thread: string | null;
	state: TaskState;
	started_at: string | null;
	closed_at: string | null;
}

/** The PlanStore surface the bus and delivery read. */
export class FakePlan {
	readonly tasks = new Map<string, FakeTask>();
	add(t: Partial<FakeTask> & { id: string }): FakeTask {
		const full: FakeTask = { title: t.id, owner: null, collaborators: [], depends_on: [], files: [], thread: null, state: "pending", started_at: null, closed_at: null, ...t };
		this.tasks.set(t.id, full);
		return full;
	}
	currentTaskOf(member: string): FakeTask | null {
		for (const t of this.tasks.values()) if (t.owner === member && (t.state === "in_progress" || t.state === "close_pending")) return t;
		return null;
	}
	view() {
		const tasks: Record<string, unknown> = {};
		for (const t of this.tasks.values())
			tasks[t.id] = { ...t, goal: "", labels: [], created_by: MANAGER, closed_by: null, summary: null, evidence: null, reopened: 0 };
		return { revision: this.tasks.size ? 1 : 0, submitted: this.tasks.size > 0, tasks } as never;
	}
}

export interface FakeThread {
	id: string;
	type: string;
	title: string;
	goal: string;
	owner: string;
	participants: string[];
	tasks: string[];
	status: "open" | "closed";
	opened_at: string;
}

/** The Forum surface the bus and delivery read (threads with a type, posts). */
export class FakeForum {
	readonly byId = new Map<string, FakeThread>();
	readonly postsBy = new Map<string, Array<{ id: string; thread: string; author: string; text: string; mentions: string[]; at: string; kind: string }>>();
	add(t: Partial<FakeThread> & { id: string; type: string }): FakeThread {
		const full: FakeThread = { title: t.id, goal: "", owner: MANAGER, participants: [MANAGER], tasks: [], status: "open", opened_at: new Date(START_MS).toISOString(), ...t };
		this.byId.set(t.id, full);
		return full;
	}
	threads(): FakeThread[] {
		return [...this.byId.values()];
	}
	thread(id: string): FakeThread {
		const t = this.byId.get(id);
		if (t === undefined) throw new Error(`no thread ${id}`);
		return t;
	}
	posts(id: string) {
		return this.postsBy.get(id) ?? [];
	}
}

/** A pi session stand-in: records steered texts; `running` marks the agent mid-turn. */
export interface FakeAgent {
	name: string;
	role: string;
	running: boolean;
	steeredTexts: string[];
	errors: string[];
	usage: { costUsd: number; llmCalls: number };
	session: { steer(text: string): Promise<void>; clearQueue(): { steering: string[] } };
}

export function fakeAgent(name: string, running = false): FakeAgent {
	const a: FakeAgent = {
		name,
		role: name === MANAGER ? "manager" : "member",
		running,
		steeredTexts: [],
		errors: [],
		usage: { costUsd: 0, llmCalls: 0 },
		session: {
			steer: async (text: string) => {
				a.steeredTexts.push(text);
			},
			clearQueue: () => ({ steering: [] }),
		},
	};
	return a;
}

export function member(name: string, state: MemberState = "working", fields: Partial<MemberRecord> = {}): MemberRecord {
	return {
		name,
		role_card: null,
		persona: null,
		state,
		tasks: [],
		current_task: null,
		tasks_done: [],
		files_touched: [],
		spawned_by: state === "unspawned" ? null : MANAGER,
		spawned_at: state === "unspawned" ? null : new Date(START_MS).toISOString(),
		last_active_at: null,
		idle_turns: 0,
		cwd: null,
		branch: null,
		system_prompt_sha256: null,
		rule_text_chars: 0,
		...fields,
	};
}

export interface Fake {
	readonly rt: ForumRuntime;
	readonly bus: HookBus;
	readonly trace: FakeTrace;
	readonly plan: FakePlan;
	readonly forum: FakeForum;
	readonly scheduler: ManualScheduler;
	readonly stats: TrialStats;
	readonly agents: Map<string, FakeAgent>;
	readonly members: Map<string, MemberRecord>;
	readonly requests: Requests;
	readonly logLines: string[];
	/** Set rt.ruleModes. */
	setRuleModes(m: RuleModes): void;
	/** Set rulebook values: forum keys, or thread type keys. */
	set(forum: { [key: string]: RuleValue }, types?: { [type: string]: { [key: string]: RuleValue } }): void;
	wakes: string[];
}

/** A fake forum runtime over the given rules. Threads `general` (T1) and `work` types exist in the rulebook. */
export function fakeRuntime(rules: readonly SandboxRule[], forumValues: { [key: string]: RuleValue } = {}, typeValues: { [type: string]: { [key: string]: RuleValue } } = {}): Fake {
	const scheduler = new ManualScheduler(START_MS);
	const trace = new FakeTrace(() => scheduler.now());
	const plan = new FakePlan();
	const forum = new FakeForum();
	const agents = new Map<string, FakeAgent>();
	const members = new Map<string, MemberRecord>();
	const requests = new Requests();
	const stats = emptyStats();
	const logLines: string[] = [];
	const tt = (extra: { [key: string]: RuleValue } = {}): ThreadTypeValues => ({ description: "", auto_open: false, auto_join: false, ...extra });
	let rulebookView: RulebookView = {
		name: "test",
		description: "",
		limits: { usd_per_trial: 10, wall_clock_sec: 9000 },
		forum: { "request.timeout_sec": 600, ...forumValues },
		thread_types: { general: tt(typeValues.general), work: tt(typeValues.work) },
		norms: "",
	};
	let ruleModes: RuleModes = ENFORCE_ALL;
	const wakes: string[] = [];
	const abort = new AbortController();
	const rt = {
		o: { mode: "forum", now: () => scheduler.now(), log: (l: string) => logLines.push(l) },
		startedAtMs: START_MS,
		stopped: null as string | null,
		stopReason: "",
		abort,
		scheduler,
		trace,
		plan,
		forum,
		agents,
		members,
		requests,
		stats,
		registry: null,
		get rulebookView() {
			return rulebookView;
		},
		get ruleModes() {
			return ruleModes;
		},
		toolCalls: new Map(),
		pendingToolCalls: new Map(),
		authorityWake: () => wakes.push(MANAGER),
		bus: () => bus,
	} as unknown as ForumRuntime;
	const bus = new HookBus(rules, forumHookHost(rt));
	const fake: Fake = {
		rt,
		bus,
		trace,
		plan,
		forum,
		scheduler,
		stats,
		agents,
		members,
		requests,
		logLines,
		wakes,
		setRuleModes: (m) => (ruleModes = m),
		set: (f, types = {}) => {
			rulebookView = {
				...rulebookView,
				forum: { ...rulebookView.forum, ...f },
				thread_types: Object.fromEntries(Object.entries(rulebookView.thread_types).map(([k, v]) => [k, { ...v, ...(types[k] ?? {}) }])),
			};
		},
	};
	created.push(fake);
	return fake;
}

const created: Fake[] = [];

/** The fakes made since the last call (a test file's afterEach checks each one's traceProblems). */
export function takeFakes(): Fake[] {
	return created.splice(0, created.length);
}

/** Adds the manager and members (with agents) to a fake runtime. */
export function team(f: Fake, ...names: Array<[string, MemberState]>): void {
	f.agents.set(MANAGER, fakeAgent(MANAGER));
	for (const [name, state] of names) {
		f.members.set(name, member(name, state));
		if (state !== "unspawned") f.agents.set(name, fakeAgent(name));
	}
}

/**
 * Everything wrong with a fake trial's trace: each event checked against trace.schema.json, and the counters the
 * summary is built from (rt.stats, requests, members' rule_text_chars) compared with the fold of the events
 * (stream D's foldDiffs, TR-5). Empty when consistent.
 */
export function traceProblems(f: Fake): string[] {
	// The events stream B writes (a test's hand-made post or task events are not checked); `$defs.event` is a
	// oneOf, so a bad event lists every branch's complaint: keep only those of its own kind's branch.
	const own = ["decision", "notification", "routing", "rule_error", "request_opened", "request_closed", "quiescent"];
	const schema = f.trace.events
		.filter((e) => own.includes(e.kind))
		.flatMap((e) => eventProblems(e).filter((p) => !/\/kind (const|enum)|required property '(schema|mode)'/.test(p)).map((p) => `event ${e.seq} ${e.kind}: ${p}`));
	const members = [...f.members.values()].map((m) => ({ name: m.name, rule_text_chars: m.rule_text_chars }));
	const summary = { rules: f.stats.rules, rule_errors: f.stats.rule_errors, notifications_dropped: f.stats.notifications_dropped, requests: f.requests.counts(), members };
	return [...schema, ...foldDiffs(summary as never, f.trace.events)];
}
