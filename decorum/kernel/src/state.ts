// The state view (P1 03 section 4, S-1 to S-11).
//
// =========================================================================================================
// Part 1 (W1.4): the helper prelude. Self-contained functions.
// =========================================================================================================
//
// Every function in this part is SELF-CONTAINED: it uses only its parameters, ECMAScript built-ins and the
// other functions of this part, by their own names. The rule sandbox (sandbox.ts) injects them into each
// rule's vm context as source text (`fn.toString()`), so a rule's handler gets effect constructors, frozen
// data and state helpers built inside its own realm: no host object or function ever enters a context
// (R-16c). The rule-test harness (testing.ts) calls the same functions natively, so a rule behaves the same
// in a test and in the kernel. Do not reference module-level values, imports or Date here; a test loads
// every function of this part into a bare context to keep it that way.
//
// The kernel's state-view builder (W1.5: trial state -> StateData) is part 2, at the end of this file.

import type {
	DecisionView,
	EffectConstructors,
	EffectRecord,
	MemberState,
	MemberView,
	PostMeta,
	RulebookView,
	StateView,
	ThreadView,
	ToolCallRecord,
	UsageView,
} from "./api.ts";
import { LEGACY_THREAD_TYPE, STATE_HISTORY_MAX } from "./constants.ts";

/**
 * The plain data behind a state view: the fields of StateView plus the histories its helpers read
 * (S-10a to S-10c). This is what the kernel serialises once per raise (JSON) and what each rule context
 * parses; `stateViewFromData` turns it into a StateView.
 */
export interface StateData {
	readonly clock: StateView["clock"];
	readonly manager: string;
	readonly limits: StateView["limits"];
	readonly plan: StateView["plan"];
	readonly members: StateView["members"];
	readonly threads: StateView["threads"];
	readonly usage: StateView["usage"];
	readonly requests: StateView["requests"];
	readonly decisions: StateView["decisions"];
	readonly rulebook: StateView["rulebook"];
	/** Thread id to post metadata, oldest first (S-10a). */
	readonly posts: { readonly [threadId: string]: readonly PostMeta[] };
	/** Agent name to tool calls, oldest first (S-10b). */
	readonly tool_calls: { readonly [member: string]: readonly ToolCallRecord[] };
	/** Rule key to effect records, oldest first (S-10c). */
	readonly effects: { readonly [ruleKey: string]: readonly EffectRecord[] };
}

/** Freezes a value and everything reachable through its own data properties (R-2). Returns the value. */
export function deepFreeze<T>(value: T): T {
	if (value === null || (typeof value !== "object" && typeof value !== "function")) return value;
	if (Object.isFrozen(value)) return value;
	Object.freeze(value);
	for (const k of Reflect.ownKeys(value as object)) {
		const d = Reflect.getOwnPropertyDescriptor(value as object, k);
		if (d && "value" in d) deepFreeze(d.value);
	}
	return value;
}

/** The effect constructors a rule factory receives (section 3.1). Effects are frozen plain objects. */
export function makeEffectConstructors(): EffectConstructors {
	const freeze = Object.freeze;
	const strings = (list: string | readonly string[]): readonly string[] =>
		freeze(typeof list === "string" ? [list] : Array.from(list, (x) => String(x)));
	return freeze({
		allow: () => freeze({ effect: "allow" as const }),
		refuse: (reason: string) => freeze({ effect: "refuse" as const, reason: String(reason) }),
		defer: (approver: string, question?: string) =>
			freeze({
				effect: "defer" as const,
				approver: String(approver),
				question: question === undefined || question === null ? null : String(question),
			}),
		notify: (agents: string | readonly string[], text: string) =>
			freeze({ effect: "notify" as const, agents: strings(agents), text: String(text) }),
		route: (routing: { readonly deliver: readonly string[]; readonly queue: readonly string[] }) =>
			freeze({ effect: "route" as const, deliver: strings(routing.deliver), queue: strings(routing.queue) }),
	});
}

/**
 * True when a repository-relative path matches a `files` glob: `*` matches within one path segment, `?` one
 * character other than `/`, `**` any number of segments (`a/**` matches everything under `a/`). Every other
 * character matches itself.
 */
export function globMatches(glob: string, path: string): boolean {
	let re = "^";
	for (let i = 0; i < glob.length; i++) {
		const c = glob[i] as string;
		if (c === "*") {
			if (glob[i + 1] === "*") {
				i++;
				if (glob[i + 1] === "/") {
					i++;
					re += "(?:.*/)?";
				} else re += ".*";
			} else re += "[^/]*";
		} else if (c === "?") re += "[^/]";
		else re += c.replace(/[.+^${}()|[\]\\]/g, "\\$&");
	}
	return new RegExp(re + "$").test(path);
}

/**
 * Builds the deeply frozen state view of S-1 to S-11 over plain data. `parseTime` turns an ISO time into
 * milliseconds (`Date.parse`; a rule context has no `Date`, so the sandbox captures it before removing it).
 */
export function stateViewFromData(data: StateData, parseTime: (iso: string) => number): StateView {
	deepFreeze(data);
	const own = (map: object, key: string): boolean => typeof key === "string" && Object.hasOwn(map, key);
	const list = <T>(map: { readonly [k: string]: readonly T[] }, key: string): readonly T[] =>
		own(map, key) ? (map[key] as readonly T[]) : Object.freeze([]);
	const tasks = () => Object.values(data.plan.tasks);
	const task = (id: string) => (own(data.plan.tasks, id) ? data.plan.tasks[id]! : null);
	const open = (t: { readonly state: string }) => t.state !== "closed" && t.state !== "cancelled";
	const view: StateView = {
		clock: data.clock,
		manager: data.manager,
		limits: data.limits,
		plan: data.plan,
		members: data.members,
		threads: data.threads,
		usage: data.usage,
		requests: data.requests,
		decisions: data.decisions,
		rulebook: data.rulebook,
		posts: (threadId) => list(data.posts, threadId),
		toolCalls: (member) => list(data.tool_calls, member),
		effects: (ruleKey) => list(data.effects, ruleKey),
		task,
		thread: (id) => (own(data.threads, id) ? data.threads[id]! : null),
		member: (name) => (own(data.members, name) ? data.members[name]! : null),
		tasksOf: (name) => Object.freeze(tasks().filter((t) => t.owner === name)),
		dependentsOf: (taskId) => Object.freeze(tasks().filter((t) => t.depends_on.includes(taskId))),
		openDependencies: (taskId) => {
			const t = task(taskId);
			if (t === null) return Object.freeze([]);
			const deps = [];
			for (const id of t.depends_on) {
				const d = task(id);
				if (d !== null && open(d)) deps.push(d);
			}
			return Object.freeze(deps);
		},
		ownersOfFile: (path) => {
			const owners: string[] = [];
			for (const t of tasks())
				if (t.owner !== null && !owners.includes(t.owner) && t.files.some((g) => globMatches(g, path))) owners.push(t.owner);
			return Object.freeze(owners);
		},
		minutesSince: (time) => (parseTime(data.clock.now) - parseTime(time)) / 60_000,
	};
	return deepFreeze(view);
}

// =========================================================================================================
// Part 2 (W1.5): the kernel's state-view builder (trial state -> StateData). Not self-contained.
// =========================================================================================================
//
// `buildStateData` turns a snapshot of the trial into the plain StateData every rule receives (hooks.ts
// serialises it once per raise, and only when an active rule handles the hook). The snapshot is structural
// (StateSource) so this module imports no runtime module: testing.ts imports state.ts and must type-check with
// no node_modules (no pi, no yaml). hooks.ts builds the snapshot from the ForumRuntime.
//
// What M1 fills (03 section 4): clock, manager, limits (the effective wall clock: the tighter of the rulebook's
// and the benchmark's), members (one per worker assigned so far), threads with post counts, post metadata,
// usage (trial and per agent), decisions, tool-call history, and the rulebook (the legacy rulebook as a view).
// What has nothing behind it before M4 is present and empty: plan, requests, usage.by_task, effects; every
// member's current_task, role_card, tasks_done, tasks_touched and files_touched.

/** A worker as the state builder needs it (the kernel's AgentHandle satisfies this). */
export interface StateAgent {
	readonly role: string;
	/** Set while its loop runs (a live worker, today's `liveWorkers`). */
	readonly loop: unknown;
	/** Set while it is inside the `wait` tool. */
	readonly waiting: unknown;
	readonly nudges: number;
	readonly usage: { readonly costUsd: number; readonly llmCalls: number };
}

/** The trial as the state builder reads it. Plain data and the forum's own records (forum.ts shapes). */
export interface StateSource {
	readonly nowMs: number;
	readonly startedAtMs: number;
	/** The manager's agent name (`authority` until M4). */
	readonly manager: string;
	/** The rulebook view (S-10); its limits are the effective ones. */
	readonly rulebook: RulebookView;
	readonly threads: readonly {
		readonly id: string;
		readonly title: string;
		readonly goal: string;
		readonly owner: string;
		readonly participants: readonly string[];
		readonly status: "open" | "closed";
		readonly openedAt: string;
	}[];
	/** A thread's posts, oldest first. */
	posts(threadId: string): readonly { readonly id: string; readonly author: string; readonly text: string; readonly mentions: readonly string[]; readonly at: string }[];
	/** Every assignment, in order (forum.assignments()). */
	readonly assignments: readonly { readonly worker: string; readonly persona: string; readonly status: string; readonly assignedAt: string }[];
	/** Agent name to agent, the manager included. */
	readonly agents: ReadonlyMap<string, StateAgent>;
	/** The last non-allow decisions, oldest first. `seq` is the trace seq of the decision's row in forum.jsonl. */
	readonly decisions: readonly DecisionView[];
	/**
	 * Agent name to its tool calls, oldest first. `seq` is the seq of the call's `tool.call` hook event (the hook
	 * bus's counter), a different space from the trace seq of `decisions`: compare seqs only within one list.
	 */
	readonly toolCalls: ReadonlyMap<string, readonly ToolCallRecord[]>;
}

const lastN = <T>(list: readonly T[]): T[] => list.slice(Math.max(0, list.length - STATE_HISTORY_MAX));
const iso = (ms: number): string => new Date(ms).toISOString();

/**
 * A member's state from the runtime (03 section 4): assigned but no session yet -> `unspawned` (counts in the
 * total, not live); a running loop -> `working`, or `waiting` inside `wait` (both live); otherwise `stopped` when
 * its assignment was stopped, else `idle`. Live members are exactly today's `liveWorkers()`, and the number of
 * members is today's `totalWorkers`.
 */
export function memberState(agent: StateAgent | undefined, assignmentStatus: string): MemberState {
	if (agent === undefined) return "unspawned";
	if (agent.loop) return agent.waiting ? "waiting" : "working";
	return assignmentStatus === "stopped" ? "stopped" : "idle";
}

/** The plain StateData of the trial now (S-1 to S-10c; see the part 2 header for what M1 fills). */
export function buildStateData(src: StateSource): StateData {
	const elapsed = Math.max(0, (src.nowMs - src.startedAtMs) / 1000);
	let spent = 0;
	for (const a of src.agents.values()) spent += a.usage.costUsd;
	const { usd_per_trial, wall_clock_sec } = src.rulebook.limits;
	const members: { [name: string]: MemberView } = {};
	const lastAssignment = new Map<string, { readonly persona: string; readonly status: string; readonly assignedAt: string }>();
	for (const a of src.assignments) lastAssignment.set(a.worker, a);
	for (const [name, a] of lastAssignment) {
		const agent = src.agents.get(name);
		members[name] = {
			name,
			role_card: null,
			persona: a.persona,
			state: memberState(agent, a.status),
			current_task: null,
			tasks_done: [],
			tasks_touched: [],
			files_touched: [],
			spawned_at: agent === undefined ? null : a.assignedAt,
			last_active_at: null,
			idle_turns: agent?.nudges ?? 0,
		};
	}
	const threads: { [id: string]: ThreadView } = {};
	const posts: { [id: string]: { id: string; author: string; at: string; kind: "note"; mentions: string[]; chars: number }[] } = {};
	for (const t of src.threads) {
		const all = src.posts(t.id);
		const postsBy: { [author: string]: number } = {};
		for (const p of all) postsBy[p.author] = (postsBy[p.author] ?? 0) + 1;
		threads[t.id] = {
			id: t.id,
			type: LEGACY_THREAD_TYPE,
			title: t.title,
			goal: t.goal,
			owner: t.owner,
			participants: [...t.participants],
			tasks: [],
			status: t.status,
			posts: all.length,
			posts_by: postsBy,
			last_post_at: all.length > 0 ? all[all.length - 1]!.at : null,
			opened_at: t.openedAt,
		};
		posts[t.id] = lastN(all).map((p) => ({ id: p.id, author: p.author, at: p.at, kind: "note" as const, mentions: [...p.mentions], chars: p.text.length }));
	}
	const byMember: { [name: string]: UsageView } = {};
	let calls = 0;
	for (const [name, a] of src.agents) {
		byMember[name] = { usd: a.usage.costUsd, llm_calls: a.usage.llmCalls, elapsed_sec: 0 };
		calls += a.usage.llmCalls;
	}
	const toolCalls: { [name: string]: ToolCallRecord[] } = {};
	for (const [name, list] of src.toolCalls) toolCalls[name] = lastN(list);
	return {
		clock: { now: iso(src.nowMs), started_at: iso(src.startedAtMs), elapsed_sec: elapsed },
		manager: src.manager,
		limits: {
			usd_per_trial,
			wall_clock_sec,
			spent_usd: spent,
			remaining_usd: usd_per_trial === null ? null : Math.max(0, usd_per_trial - spent),
			remaining_sec: wall_clock_sec === null ? null : Math.max(0, wall_clock_sec - elapsed),
		},
		plan: { revision: 0, submitted: false, tasks: {} },
		members,
		threads,
		usage: { trial: { usd: spent, llm_calls: calls, elapsed_sec: elapsed }, by_member: byMember, by_task: {} },
		requests: [],
		decisions: lastN(src.decisions),
		rulebook: src.rulebook,
		posts,
		tool_calls: toolCalls,
		effects: {},
	};
}
