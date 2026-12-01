// The plan: tasks, team and planned threads; task states and their transitions (02 section 3, P-1..P-9;
// 03 H-3..H-7). M4 S0 stub: the types and the class surface other streams call. Stream C implements.
//
// One PlanStore per forum trial (ForumRuntime.plan). Tools (tools/manager.ts, tools/member.ts) change it only after
// the matching hook allowed the action; the state view (state.ts) and the summary (trace.ts) read it.

import type { IsoTime, PlanChange, PlanSubmission, PlanView, PlannedThread, TaskState, TeamEntry } from "./api.ts";
import type { TraceTask } from "./trace.ts";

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
}

export class PlanStore {
	/** 0 until `submit_plan` is accepted, then 1, +1 per amendment (S-4). */
	revision = 0;
	submitted = false;
	readonly tasks = new Map<string, TaskRecord>();
	readonly team: TeamEntry[] = [];
	readonly threads: PlannedThread[] = [];

	/** P-4: the plan's structural problem (tool error text), or null. Checked before any hook. */
	check(_plan: PlanSubmission): string | null {
		throw new Error("not implemented (stream C)");
	}
	/** P-2: the id the next created task gets (`K1`, `K2`, ...). */
	nextTaskId(): string {
		throw new Error("not implemented (stream C)");
	}
	/** Accept a submitted plan (after `plan.submit` allowed): creates its tasks, revision 1. */
	submit(_plan: PlanSubmission, _by: string, _at: IsoTime): void {
		throw new Error("not implemented (stream C)");
	}
	/** Apply one change (after `plan.amend` allowed): revision +1. */
	amend(_change: PlanChange, _by: string, _at: IsoTime): void {
		throw new Error("not implemented (stream C)");
	}
	/** The task with this id; throws a tool error naming the known ids. */
	task(_id: string): TaskRecord {
		throw new Error("not implemented (stream C)");
	}
	/** Move a task to a new state (P-5 transitions), stamping started_at/closed_at. */
	setState(_id: string, _state: TaskState, _at: IsoTime, _fields?: Partial<Pick<TaskRecord, "owner" | "closed_by" | "summary" | "evidence">>): TaskRecord {
		throw new Error("not implemented (stream C)");
	}
	/** The member's `in_progress` or `close_pending` task, or null (one task in progress per member). */
	currentTaskOf(_member: string): TaskRecord | null {
		throw new Error("not implemented (stream C)");
	}
	/** The state view's plan (S-4; state.ts). */
	view(): PlanView {
		throw new Error("not implemented (stream C)");
	}
	/** summary.json `plan.tasks` and trace `plan_submitted.plan.tasks` ($defs.task). */
	traceTasks(): TraceTask[] {
		throw new Error("not implemented (stream C)");
	}
}
