// The plan: tasks, team and planned threads; task states and their transitions (02 section 3.2, P-1..P-8;
// 03 H-3..H-7). Pure data and checks: no hook is raised here. The tools (tools/actions.ts) raise the hooks and
// change the plan only after the matching hook allowed the action (F-12a: synchronously, in the same step).
//
// One PlanStore per forum trial (ForumRuntime.plan). The state view (state.ts) reads `view()`, the summary
// (trace.ts) and `plan_submitted` read `traceTasks()` / `tracePlan()`.

import type { IsoTime, PlanChange, PlanSubmission, PlanView, PlannedTask, PlannedThread, TaskState, TaskUpdate, TeamEntry } from "./api.ts";
import { MEMBER_NAME_RE, RESERVED_MEMBER_NAMES, memberDefaultName } from "./constants.ts";
import type { TracePlan, TraceTask } from "./trace.ts";

/** A plan or task error that is not a rule decision (T-3): the tool reports it and logs a `note`. */
export class PlanError extends Error {}

/** One task as the kernel keeps it (TaskView plus what the trace and the brief need). */
export interface TaskRecord {
	id: string;
	title: string;
	goal: string;
	instructions: string;
	labels: string[];
	owner: string | null;
	collaborators: string[];
	depends_on: string[];
	files: string[];
	thread: string | null;
	state: TaskState;
	created_by: string;
	created_at: IsoTime;
	started_at: IsoTime | null;
	closed_at: IsoTime | null;
	closed_by: string | null;
	summary: string | null;
	evidence: string | null;
	reopened: number;
	/** P-7: owned tasks start in assignment order; this is the order stamp of the current owner's assignment. */
	assigned_order: number;
	/** The tool call id of the action that gave the task its owner (member_spawned.spawned_by), or null. */
	assigned_by_call: string | null;
}

/** What a plan's structural check needs from outside the plan (P-4). */
export interface PlanCheckContext {
	/** Thread type names of the rulebook. */
	readonly threadTypes: readonly string[];
	/** Role card names of the version's team/ folder; when given, a team entry naming another card is an error. */
	readonly roleCards?: readonly string[];
}

/** submit_plan's raw input (04 section 1.3) before ids and default names are resolved. */
export interface RawPlan {
	readonly tasks: readonly RawTask[];
	readonly team: readonly { readonly name?: string | null; readonly role_card?: string | null; readonly persona?: string | null }[];
	readonly threads?: readonly { readonly type: string; readonly title: string; readonly goal: string; readonly tasks?: readonly string[] }[];
}

export interface RawTask {
	readonly title: string;
	readonly goal: string;
	readonly instructions?: string;
	readonly owner?: string | null;
	readonly collaborators?: readonly string[];
	readonly depends_on?: readonly string[];
	readonly files?: readonly string[];
	readonly labels?: readonly string[];
}

/**
 * P-6, the task transitions the kernel allows (from -> to). Anything else is a tool error. `pending -> pending`
 * is a change of owner (assign_task, claim_task) and `in_progress -> pending` a reassignment that frees the owner.
 */
export const TRANSITIONS: { readonly [from in TaskState]: readonly TaskState[] } = {
	pending: ["in_progress", "pending", "cancelled"],
	in_progress: ["closed", "close_pending", "stalled", "pending", "cancelled"],
	close_pending: ["closed", "in_progress"],
	closed: ["pending"],
	stalled: ["pending", "closed", "cancelled"],
	cancelled: [],
};

export function canTransition(from: TaskState, to: TaskState): boolean {
	return TRANSITIONS[from].includes(to);
}

/** A `files` entry must be a repository-relative glob: not absolute, no `..` segment, not empty (P-4). */
export function fileGlobProblem(glob: string): string | null {
	if (typeof glob !== "string" || glob.trim() === "") return "a files entry is empty";
	if (glob.startsWith("/") || /^[A-Za-z]:[\\/]/.test(glob) || glob.startsWith("~")) return `files entry "${glob}" is absolute; give a path relative to the repository`;
	if (glob.split(/[\\/]/).includes("..")) return `files entry "${glob}" leaves the repository (..); give a path inside it`;
	return null;
}

/** A member name problem (02 section 3.1; resolution 8 reserves `all` and `kernel`), or null. */
export function memberNameProblem(name: string): string | null {
	if (!MEMBER_NAME_RE.test(name)) return `"${name}" is not a valid member name: lowercase letters, digits and -, starting with a letter, at most 24 characters`;
	if (RESERVED_MEMBER_NAMES.includes(name)) return `"${name}" is reserved and cannot be a member name`;
	return null;
}

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const strs = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

export class PlanStore {
	/** 0 until `submit_plan` is accepted, then 1, +1 per amendment (S-4). */
	revision = 0;
	submitted = false;
	readonly tasks = new Map<string, TaskRecord>();
	readonly team: TeamEntry[] = [];
	readonly threads: PlannedThread[] = [];
	private nTasks = 0;
	private nAssigned = 0;

	// ---------------------------------------------------------------------------------------------------
	// Building and checking a plan
	// ---------------------------------------------------------------------------------------------------

	/**
	 * Resolves a raw submit_plan input into a PlanSubmission: ids K<n> in list order (continuing after existing
	 * tasks), default member names m1, m2, ... for unnamed team entries (the lowest unused), null card/persona.
	 */
	normalize(raw: RawPlan): PlanSubmission {
		const team = Array.isArray(raw.team) ? raw.team : [];
		const taken = new Set<string>([...this.team.map((t) => t.name), ...team.map((t) => str(t?.name).trim().toLowerCase()).filter(Boolean)]);
		let n = 0;
		const nextName = (): string => {
			let name: string;
			do name = memberDefaultName(++n);
			while (taken.has(name));
			taken.add(name);
			return name;
		};
		const resolvedTeam: TeamEntry[] = team.map((t) => {
			const given = str(t?.name).trim().toLowerCase();
			return { name: given || nextName(), role_card: str(t?.role_card).trim() || null, persona: str(t?.persona).trim() || null };
		});
		const tasks: PlannedTask[] = (Array.isArray(raw.tasks) ? raw.tasks : []).map((t, i) => ({
			id: `K${this.nTasks + i + 1}`,
			title: str(t?.title).trim(),
			goal: str(t?.goal).trim(),
			instructions: str(t?.instructions).trim(),
			owner: str(t?.owner).trim().toLowerCase() || null,
			collaborators: strs(t?.collaborators).map((c) => c.trim().toLowerCase()),
			depends_on: strs(t?.depends_on).map((d) => d.trim().toUpperCase()),
			files: strs(t?.files).map((f) => f.trim()),
			labels: strs(t?.labels),
		}));
		const threads: PlannedThread[] = (Array.isArray(raw.threads) ? raw.threads : []).map((th) => ({
			type: str(th?.type).trim(),
			title: str(th?.title).trim(),
			goal: str(th?.goal).trim(),
			tasks: strs(th?.tasks).map((x) => x.trim().toUpperCase()),
		}));
		return { tasks, team: resolvedTeam, threads };
	}

	/** P-4: the plan's first structural problem (tool error text), or null. Checked before any hook. */
	check(plan: PlanSubmission, ctx: PlanCheckContext = { threadTypes: [] }): string | null {
		if (this.submitted) return "A plan was already submitted; change it with amend_plan.";
		if (plan.tasks.length === 0) return "A plan needs at least one task.";
		const names = new Set<string>();
		for (const m of plan.team) {
			const p = memberNameProblem(m.name);
			if (p) return `Team: ${p}.`;
			if (names.has(m.name)) return `Team: the member name "${m.name}" is used twice; give each member its own name.`;
			names.add(m.name);
			if (m.role_card !== null && ctx.roleCards && !ctx.roleCards.includes(m.role_card))
				return `Team: ${m.name}'s role card "${m.role_card}" does not exist. Cards: ${ctx.roleCards.join(", ") || "none"}.`;
		}
		const ids = new Set(plan.tasks.map((t) => t.id));
		for (const t of plan.tasks) {
			const p = this.taskProblem(t, ids, names);
			if (p) return p;
		}
		const cycle = findCycle(new Map(plan.tasks.map((t) => [t.id, t.depends_on])));
		if (cycle) return `The dependencies form a cycle: ${cycle.join(" -> ")}. Remove one of them.`;
		const threaded = new Map<string, number>();
		for (const [i, th] of plan.threads.entries()) {
			if (!ctx.threadTypes.includes(th.type)) return `Thread ${i + 1}: there is no thread type "${th.type}". Types: ${ctx.threadTypes.join(", ") || "none"}.`;
			if (!th.title) return `Thread ${i + 1} needs a title.`;
			for (const id of th.tasks) {
				if (!ids.has(id)) return `Thread ${i + 1} ("${th.title}") names task ${id}, which is not in the plan. Tasks: ${[...ids].join(", ")}.`;
				if (threaded.has(id)) return `Task ${id} is in two threads (${threaded.get(id)! + 1} and ${i + 1}); a task has at most one thread.`;
				threaded.set(id, i);
			}
		}
		return null;
	}

	/** One task's structural problem (P-4): title, dependencies, owner and collaborators, files. */
	private taskProblem(t: PlannedTask, ids: ReadonlySet<string>, team: ReadonlySet<string>): string | null {
		if (!t.title) return `Task ${t.id} needs a title.`;
		for (const d of t.depends_on) {
			if (d === t.id) return `Task ${t.id} depends on itself.`;
			if (!ids.has(d) && !this.tasks.has(d)) return `Task ${t.id} depends on ${d}, which does not exist. Tasks: ${[...new Set([...this.tasks.keys(), ...ids])].join(", ")}.`;
		}
		if (t.owner !== null && !team.has(t.owner)) return `Task ${t.id}'s owner "${t.owner}" is not in the team. Team: ${[...team].join(", ") || "none"}.`;
		for (const c of t.collaborators) if (!team.has(c)) return `Task ${t.id}'s collaborator "${c}" is not in the team. Team: ${[...team].join(", ") || "none"}.`;
		for (const f of t.files) {
			const p = fileGlobProblem(f);
			if (p) return `Task ${t.id}: ${p}.`;
		}
		return null;
	}

	/** P-4 for one amendment: the change's structural problem against the current plan, or null. */
	checkChange(change: PlanChange): string | null {
		if (!this.submitted) return "There is no plan yet; submit one with submit_plan first.";
		const team = new Set(this.team.map((m) => m.name));
		switch (change.kind) {
			case "add_task":
				return this.taskProblem(change.task, new Set([change.task.id]), team);
			case "update_task": {
				const t = this.tasks.get(change.task);
				if (!t) return this.unknownTask(change.task);
				if (t.state === "closed" || t.state === "cancelled") return `Task ${t.id} is ${t.state}; reopen it first or add a new task.`;
				const f = change.fields;
				const merged: PlannedTask = {
					id: t.id,
					title: f.title !== undefined ? f.title : t.title,
					goal: f.goal ?? t.goal,
					instructions: f.instructions ?? t.instructions,
					owner: t.owner,
					collaborators: f.collaborators ?? t.collaborators,
					depends_on: f.depends_on ?? t.depends_on,
					files: f.files ?? t.files,
					labels: f.labels ?? t.labels,
				};
				const p = this.taskProblem(merged, new Set(), team);
				if (p) return p;
				if (f.depends_on) {
					const deps = new Map([...this.tasks.values()].map((x) => [x.id, x.id === t.id ? [...f.depends_on!] : x.depends_on]));
					const cycle = findCycle(deps);
					if (cycle) return `The dependencies would form a cycle: ${cycle.join(" -> ")}.`;
				}
				return null;
			}
			case "cancel_task": {
				const t = this.tasks.get(change.task);
				if (!t) return this.unknownTask(change.task);
				if (!canTransition(t.state, "cancelled")) return `Task ${t.id} is ${t.state} and cannot be cancelled (only pending, in_progress or stalled tasks can).`;
				return null;
			}
			case "reopen_task": {
				const t = this.tasks.get(change.task);
				if (!t) return this.unknownTask(change.task);
				if (t.state !== "closed" && t.state !== "stalled") return `Task ${t.id} is ${t.state}; only a closed or stalled task can be reopened.`;
				return null;
			}
			case "add_member": {
				const p = memberNameProblem(change.member.name);
				if (p) return `${p}.`;
				if (team.has(change.member.name)) return `The team already has a member named "${change.member.name}".`;
				return null;
			}
		}
	}

	private unknownTask(id: string): string {
		return `No task "${id}". Tasks: ${[...this.tasks.keys()].join(", ") || "none yet"}.`;
	}

	/** P-2: the id the next created task gets (`K1`, `K2`, ...). */
	nextTaskId(): string {
		return `K${this.nTasks + 1}`;
	}

	/** A free default member name (m1, m2, ...): the lowest not in the team. */
	nextMemberName(): string {
		const taken = new Set(this.team.map((t) => t.name));
		let n = 0;
		let name: string;
		do name = memberDefaultName(++n);
		while (taken.has(name));
		return name;
	}

	// ---------------------------------------------------------------------------------------------------
	// Changing the plan (after the hook allowed it)
	// ---------------------------------------------------------------------------------------------------

	/** Accept a submitted plan (after `plan.submit` allowed): creates its tasks and links threads, revision 1. */
	submit(plan: PlanSubmission, by: string, at: IsoTime, opts: { readonly threadIds?: readonly (string | null)[]; readonly callId?: string | null } = {}): void {
		if (this.submitted) throw new PlanError("A plan was already submitted; change it with amend_plan.");
		this.team.push(...plan.team.map((m) => ({ ...m })));
		this.threads.push(...plan.threads.map((t) => ({ ...t, tasks: [...t.tasks] })));
		for (const t of plan.tasks) this.create(t, by, at, opts.callId ?? null);
		plan.threads.forEach((th, i) => {
			const id = opts.threadIds?.[i];
			if (id) for (const k of th.tasks) this.tasks.get(k)!.thread = id;
		});
		this.submitted = true;
		this.revision = 1;
	}

	private create(t: PlannedTask, by: string, at: IsoTime, callId: string | null): TaskRecord {
		const rec: TaskRecord = {
			id: t.id,
			title: t.title,
			goal: t.goal,
			instructions: t.instructions,
			labels: [...t.labels],
			owner: t.owner,
			collaborators: [...t.collaborators],
			depends_on: [...t.depends_on],
			files: [...t.files],
			thread: null,
			state: "pending",
			created_by: by,
			created_at: at,
			started_at: null,
			closed_at: null,
			closed_by: null,
			summary: null,
			evidence: null,
			reopened: 0,
			assigned_order: t.owner !== null ? ++this.nAssigned : 0,
			assigned_by_call: t.owner !== null ? callId : null,
		};
		this.tasks.set(rec.id, rec);
		this.nTasks = Math.max(this.nTasks, Number(rec.id.slice(1)) || this.nTasks + 1);
		return rec;
	}

	/** Apply one change (after `plan.amend` allowed): revision +1. Returns the task the change concerns, if any. */
	amend(change: PlanChange, by: string, at: IsoTime): TaskRecord | null {
		const p = this.checkChange(change);
		if (p) throw new PlanError(p);
		let task: TaskRecord | null = null;
		switch (change.kind) {
			case "add_task":
				task = this.create(change.task, by, at, null);
				break;
			case "update_task":
				task = this.task(change.task);
				applyUpdate(task, change.fields);
				break;
			case "cancel_task":
				task = this.setState(change.task, "cancelled", at, { closed_by: by, summary: change.reason });
				break;
			case "reopen_task":
				task = this.setState(change.task, "pending", at);
				task.reopened++;
				task.closed_at = null;
				task.closed_by = null;
				break;
			case "add_member":
				this.team.push({ ...change.member });
				break;
		}
		this.revision++;
		return task;
	}

	/** The task with this id; throws a PlanError naming the known ids. */
	task(id: string): TaskRecord {
		const t = this.tasks.get(String(id).trim().toUpperCase());
		if (!t) throw new PlanError(this.unknownTask(id));
		return t;
	}

	/** Move a task to a new state (P-6 transitions), stamping started_at/closed_at. Throws PlanError on an invalid transition. */
	setState(id: string, state: TaskState, at: IsoTime, fields: Partial<Pick<TaskRecord, "owner" | "closed_by" | "summary" | "evidence">> = {}): TaskRecord {
		const t = this.task(id);
		if (!canTransition(t.state, state)) throw new PlanError(`Task ${t.id} is ${t.state}; it cannot become ${state}.`);
		t.state = state;
		if (state === "in_progress" && t.started_at === null) t.started_at = at;
		if (state === "closed" || state === "cancelled") t.closed_at = at;
		if (fields.owner !== undefined) this.setOwner(t, fields.owner, null);
		if (fields.closed_by !== undefined) t.closed_by = fields.closed_by;
		if (fields.summary !== undefined) t.summary = fields.summary;
		if (fields.evidence !== undefined) t.evidence = fields.evidence;
		return t;
	}

	/** Give a task a (new) owner: it joins the end of that owner's queue (P-7). */
	setOwner(t: TaskRecord, owner: string | null, callId: string | null): void {
		t.owner = owner;
		t.assigned_order = owner !== null ? ++this.nAssigned : 0;
		t.assigned_by_call = owner !== null ? callId : null;
	}

	// ---------------------------------------------------------------------------------------------------
	// Queries
	// ---------------------------------------------------------------------------------------------------

	/** The member's `in_progress` or `close_pending` task, or null (one task in progress per member, P-7). */
	currentTaskOf(member: string): TaskRecord | null {
		for (const t of this.tasks.values()) if (t.owner === member && (t.state === "in_progress" || t.state === "close_pending")) return t;
		return null;
	}

	/** Tasks this agent owns, in creation order. */
	tasksOf(member: string): TaskRecord[] {
		return [...this.tasks.values()].filter((t) => t.owner === member);
	}

	/** The member's pending owned tasks in assignment order (P-7). */
	pendingOf(member: string): TaskRecord[] {
		return this.tasksOf(member)
			.filter((t) => t.state === "pending")
			.sort((a, b) => a.assigned_order - b.assigned_order);
	}

	/**
	 * H-6: tasks the kernel may try to start now: pending, with an owner who has no task in progress, in
	 * assignment order (so each owner's first pending task comes first).
	 */
	startCandidates(): TaskRecord[] {
		return [...this.tasks.values()]
			.filter((t) => t.state === "pending" && t.owner !== null && this.currentTaskOf(t.owner) === null)
			.sort((a, b) => a.assigned_order - b.assigned_order);
	}

	/** Dependencies of this task that are neither closed nor cancelled (a stalled one is open; H-6). */
	openDependencies(id: string): string[] {
		return this.task(id).depends_on.filter((d) => {
			const s = this.tasks.get(d)?.state;
			return s !== "closed" && s !== "cancelled";
		});
	}

	/** Tasks that depend on this task. */
	dependentsOf(id: string): TaskRecord[] {
		return [...this.tasks.values()].filter((t) => t.depends_on.includes(id));
	}

	/** Ids of tasks that are neither closed nor cancelled (trial.end `open_tasks`). */
	openTasks(): string[] {
		return [...this.tasks.values()].filter((t) => t.state !== "closed" && t.state !== "cancelled").map((t) => t.id);
	}

	/** The state view's plan (S-4; state.ts). */
	view(): PlanView {
		const tasks: { [id: string]: PlanView["tasks"][string] } = {};
		for (const t of this.tasks.values())
			tasks[t.id] = {
				id: t.id,
				title: t.title,
				goal: t.goal,
				labels: [...t.labels],
				owner: t.owner,
				collaborators: [...t.collaborators],
				depends_on: [...t.depends_on],
				files: [...t.files],
				thread: t.thread,
				state: t.state,
				created_by: t.created_by,
				started_at: t.started_at,
				closed_at: t.closed_at,
				closed_by: t.closed_by,
				summary: t.summary,
				evidence: t.evidence,
				reopened: t.reopened,
			};
		return { revision: this.revision, submitted: this.submitted, tasks };
	}

	/** summary.json `plan.tasks` and trace `plan_submitted.plan.tasks` ($defs.task). */
	traceTasks(): TraceTask[] {
		return [...this.tasks.values()].map((t) => ({
			id: t.id,
			title: t.title,
			goal: t.goal,
			instructions: t.instructions,
			labels: [...t.labels],
			owner: t.owner,
			collaborators: [...t.collaborators],
			depends_on: [...t.depends_on],
			files: [...t.files],
			thread: t.thread,
			state: t.state,
			created_by: t.created_by,
			created_at: t.created_at,
			started_at: t.started_at,
			closed_at: t.closed_at,
			closed_by: t.closed_by,
			summary: t.summary,
			evidence: t.evidence,
			reopened: t.reopened,
		}));
	}

	/** trace `plan_submitted.plan` ($defs.plan). */
	tracePlan(): TracePlan {
		return {
			revision: this.revision,
			tasks: this.traceTasks(),
			team: this.team.map((m) => ({ name: m.name, role_card: m.role_card, persona: m.persona })),
			threads: this.threads.map((t) => ({ type: t.type, title: t.title, goal: t.goal, tasks: [...t.tasks] })),
		};
	}
}

function applyUpdate(t: TaskRecord, f: TaskUpdate): void {
	if (f.title !== undefined) t.title = f.title;
	if (f.goal !== undefined) t.goal = f.goal;
	if (f.instructions !== undefined) t.instructions = f.instructions;
	if (f.collaborators !== undefined) t.collaborators = [...f.collaborators];
	if (f.depends_on !== undefined) t.depends_on = [...f.depends_on];
	if (f.files !== undefined) t.files = [...f.files];
	if (f.labels !== undefined) t.labels = [...f.labels];
}

/** A dependency cycle as a path of ids (first id repeated at the end), or null. Unknown ids are ignored. */
export function findCycle(deps: ReadonlyMap<string, readonly string[]>): string[] | null {
	const state = new Map<string, 1 | 2>();
	const path: string[] = [];
	const visit = (id: string): string[] | null => {
		const s = state.get(id);
		if (s === 2) return null;
		if (s === 1) return [...path.slice(path.indexOf(id)), id];
		state.set(id, 1);
		path.push(id);
		for (const d of deps.get(id) ?? []) {
			if (!deps.has(d)) continue;
			const c = visit(d);
			if (c) return c;
		}
		path.pop();
		state.set(id, 2);
		return null;
	};
	for (const id of [...deps.keys()].sort(byTaskId)) {
		const c = visit(id);
		if (c) return c;
	}
	return null;
}

/** K2 before K10. */
export function byTaskId(a: string, b: string): number {
	return (Number(a.slice(1)) || 0) - (Number(b.slice(1)) || 0) || (a < b ? -1 : a > b ? 1 : 0);
}
