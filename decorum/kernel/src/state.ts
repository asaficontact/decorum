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
	MemberView,
	PlanView,
	PostMeta,
	RequestView,
	RulebookView,
	StateView,
	ThreadView,
	ToolCallRecord,
	UsageView,
} from "./api.ts";
import { STATE_HISTORY_MAX } from "./constants.ts";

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
// Part 2 (W1.5, M4 v2): the kernel's state-view builder (trial state -> StateData). Not self-contained.
// =========================================================================================================
//
// `buildStateData` turns a snapshot of the trial into the plain StateData every rule receives (hooks.ts
// serialises it once per raise, and only when an active rule handles the hook). The snapshot is structural
// (StateSource) so this module imports no runtime module: testing.ts imports state.ts and must type-check with
// no node_modules. hooks.ts `forumHookHost` builds the snapshot from the ForumRuntime: the plan (PlanStore.view),
// the members (MemberRecord, unspawned ones included, with their role cards), the forum's threads and posts, the
// agents' usage, the pending requests, and the bus's own histories (decisions S-9, effects S-10c, usage by task).

/** What the hook bus keeps itself and adds to every snapshot (S-9, S-10c, S-7 `by_task`). */
export interface StateExtras {
	/** The last non-allow decisions, oldest first. `seq` is the trace seq of the decision's event. */
	readonly decisions: readonly DecisionView[];
	/** Rule key to its effects, oldest first. */
	readonly effects: ReadonlyMap<string, readonly EffectRecord[]>;
	/** Task id to the usage accounted while it was its owner's current task (usage.update). */
	readonly usageByTask: ReadonlyMap<string, { readonly usd: number; readonly llm_calls: number }>;
}

/** The trial as the state builder reads it. Plain data. */
export interface StateSource extends StateExtras {
	readonly nowMs: number;
	readonly startedAtMs: number;
	/** The manager's agent name (S-2). */
	readonly manager: string;
	/** The resolved rulebook (S-10); its limits are the effective ones. */
	readonly rulebook: RulebookView;
	/** S-4. */
	readonly plan: PlanView;
	/** S-5, in creation order. The manager is not a member. */
	readonly members: readonly MemberView[];
	/** S-6 without the post counts (derived from `posts`). */
	readonly threads: readonly Omit<ThreadView, "posts" | "posts_by" | "last_post_at">[];
	/** A thread's post metadata, oldest first (S-10a). */
	posts(threadId: string): readonly PostMeta[];
	/** Agent name (manager included) to usage. */
	readonly usage: ReadonlyMap<string, { readonly usd: number; readonly llm_calls: number }>;
	/** S-8: pending requests. */
	readonly requests: readonly RequestView[];
	/**
	 * Agent name to its tool calls, oldest first. `seq` is the seq of the call's `tool.call` hook event (the hook
	 * bus's counter), a different space from the trace seq of `decisions`: compare seqs only within one list.
	 */
	readonly toolCalls: ReadonlyMap<string, readonly ToolCallRecord[]>;
}

const lastN = <T>(list: readonly T[]): T[] => list.slice(Math.max(0, list.length - STATE_HISTORY_MAX));
const iso = (ms: number): string => new Date(ms).toISOString();

/** The plain StateData of the trial now (S-1 to S-10c). */
export function buildStateData(src: StateSource): StateData {
	const elapsed = Math.max(0, (src.nowMs - src.startedAtMs) / 1000);
	let spent = 0;
	let calls = 0;
	const byMember: { [name: string]: UsageView } = {};
	for (const [name, u] of src.usage) {
		spent += u.usd;
		calls += u.llm_calls;
		byMember[name] = { usd: u.usd, llm_calls: u.llm_calls, elapsed_sec: elapsed };
	}
	const { usd_per_trial, wall_clock_sec } = src.rulebook.limits;
	const members: { [name: string]: MemberView } = {};
	for (const m of src.members) members[m.name] = m;
	const threads: { [id: string]: ThreadView } = {};
	const posts: { [id: string]: PostMeta[] } = {};
	for (const t of src.threads) {
		const all = src.posts(t.id);
		const postsBy: { [author: string]: number } = {};
		for (const p of all) postsBy[p.author] = (postsBy[p.author] ?? 0) + 1;
		threads[t.id] = { ...t, participants: [...t.participants], tasks: [...t.tasks], posts: all.length, posts_by: postsBy, last_post_at: all.length > 0 ? all[all.length - 1]!.at : null };
		posts[t.id] = lastN(all).map((p) => ({ ...p, mentions: [...p.mentions] }));
	}
	const byTask: { [task: string]: UsageView } = {};
	for (const [id, u] of src.usageByTask) {
		const t = src.plan.tasks[id];
		const from = t?.started_at ? Date.parse(t.started_at) : null;
		const to = t?.closed_at ? Date.parse(t.closed_at) : src.nowMs;
		byTask[id] = { usd: u.usd, llm_calls: u.llm_calls, elapsed_sec: from === null ? 0 : Math.max(0, (to - from) / 1000) };
	}
	const toolCalls: { [name: string]: ToolCallRecord[] } = {};
	for (const [name, list] of src.toolCalls) toolCalls[name] = lastN(list);
	const effects: { [rule: string]: EffectRecord[] } = {};
	for (const [rule, list] of src.effects) effects[rule] = lastN(list);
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
		plan: src.plan,
		members,
		threads,
		usage: { trial: { usd: spent, llm_calls: calls, elapsed_sec: elapsed }, by_member: byMember, by_task: byTask },
		requests: [...src.requests],
		decisions: lastN(src.decisions),
		rulebook: src.rulebook,
		posts,
		tool_calls: toolCalls,
		effects,
	};
}
