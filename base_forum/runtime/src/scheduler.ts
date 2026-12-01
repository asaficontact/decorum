// Time, injected (phase 1 W0.3): the runtime's one source of the clock and of timers. Production runs on the real
// clock (realScheduler); tests pass a ManualScheduler and advance it explicitly, so no test waits on a real timer.

/** A pending timer, as the scheduler that made it returns it; only that scheduler's clearTimeout reads it. */
export type TimerHandle = unknown;

export interface Scheduler {
	/** Milliseconds since the epoch, as Date.now(). */
	now(): number;
	setTimeout(fn: () => void, ms: number): TimerHandle;
	clearTimeout(handle: TimerHandle): void;
}

/** The real clock and Node's timers. */
export const realScheduler: Scheduler = {
	now: () => Date.now(),
	setTimeout: (fn, ms) => setTimeout(fn, ms),
	clearTimeout: (handle) => clearTimeout(handle as NodeJS.Timeout),
};

/**
 * A clock that moves only when told to, for tests. Timers fire during advance(), in order of their due time (ties in
 * the order they were set), each with now() at its due time. Between two firings advance() yields one macrotask, so
 * promise chains a timer starts settle before the next timer fires, as with Node's timers (a timer cleared by the
 * continuation of an earlier one does not fire).
 */
export class ManualScheduler implements Scheduler {
	private t: number;
	private nextId = 0;
	private readonly timers = new Map<number, { at: number; fn: () => void }>();

	constructor(startMs = Date.UTC(2026, 0, 1)) {
		this.t = startMs;
	}

	now(): number {
		return this.t;
	}

	setTimeout(fn: () => void, ms: number): TimerHandle {
		const id = ++this.nextId;
		this.timers.set(id, { at: this.t + Math.max(0, ms || 0), fn });
		return id;
	}

	clearTimeout(handle: TimerHandle): void {
		this.timers.delete(handle as number);
	}

	/** Timers set and not yet fired or cleared. */
	get pending(): number {
		return this.timers.size;
	}

	/**
	 * Move the clock forward by `ms`, firing every timer that falls due on the way (including ones those set). If a
	 * timer throws, the error propagates and the clock stays at that timer's due time; the timers after it have not
	 * fired, and a further advance() fires them. Await each advance() before the next: two at once would interleave.
	 */
	async advance(ms: number): Promise<void> {
		const end = this.t + Math.max(0, ms);
		for (;;) {
			let due: [number, { at: number; fn: () => void }] | undefined;
			for (const e of this.timers) if (e[1].at <= end && (!due || e[1].at < due[1].at)) due = e;
			if (!due) break;
			this.timers.delete(due[0]);
			this.t = due[1].at;
			due[1].fn();
			await new Promise<void>((resolve) => setImmediate(resolve));
		}
		this.t = end;
	}
}
