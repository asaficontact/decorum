// Requests: what a `defer` opens (F-14..F-22, 03 section 3.3). The manager decides them with `decide`; the kernel
// re-raises the hook with `approved: {by, request}` on approval; pending requests expire after
// `request.timeout_sec` and all at trial end. M4 S0 stub; stream B implements.

import type { HookName, IsoTime, RequestView } from "./api.ts";
import type { RequestState } from "./trace.ts";

export interface RequestRecord {
	/** `R1`, `R2`, ... */
	id: string;
	hook: HookName;
	requester: string;
	approver: string;
	/** The deferring rule's key. */
	rule: string;
	question: string | null;
	state: RequestState;
	opened_at: IsoTime;
	closed_at: IsoTime | null;
	note: string | null;
	task: string | null;
	thread: string | null;
	/** The deferred event's fields, re-raised on approval as the requester (F-19). */
	fields: unknown;
}

export class Requests {
	readonly all = new Map<string, RequestRecord>();

	/** Open a request for a deferred action (logs `request_opened`, tells the approver). */
	open(_r: Omit<RequestRecord, "id" | "state" | "closed_at" | "note">): RequestRecord {
		throw new Error("not implemented (stream B)");
	}
	/** The manager's `decide` tool: approve (re-raise) or reject; logs `request_closed`. Returns the tool result text. */
	decide(_id: string, _decision: "approve" | "reject", _by: string, _note: string | null): string {
		throw new Error("not implemented (stream B)");
	}
	/** Expire every pending request older than `request.timeout_sec` (scheduler), or all of them (`all`, trial end). */
	expire(_now: IsoTime, _all?: boolean): RequestRecord[] {
		throw new Error("not implemented (stream B)");
	}
	/** Pending requests for the state view (S-8). */
	pending(): RequestView[] {
		throw new Error("not implemented (stream B)");
	}
	/** summary.json `requests`. */
	counts(): { opened: number; approved: number; rejected: number; expired: number; approved_then_refused: number } {
		throw new Error("not implemented (stream B)");
	}
}
