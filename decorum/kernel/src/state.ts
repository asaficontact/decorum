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
// The kernel's state-view builder (W1.5: trial state -> StateData) is added to this file in part 2.

import type { EffectConstructors, StateView, PostMeta, ToolCallRecord, EffectRecord } from "./api.ts";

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
