// `node --import ./test/coverage-preload.ts --test ...` with DECORUM_COVERAGE_DIR set: collect hook coverage from every
// forum trial this test process runs (W4.9; test/coverage-report.ts). Without the variable it does nothing.
//
// It wraps `ForumRuntime.prototype.run`: before the trial starts, the runtime's hook bus (field `hooks`, whether set
// in the constructor or later during `run`) gets a coverage observer; when the trial ends, its trace kinds, rulebook
// in force and tool calls are read. The process writes its collection to the directory when it exits.

import { COVERAGE_DIR_ENV, Collector, observeBus } from "./coverage-report.ts";

const dir = process.env[COVERAGE_DIR_ENV];

if (dir !== undefined && dir !== "") {
	const collector = new Collector();
	process.on("exit", () => collector.flush(dir));
	const { ForumRuntime } = await import("../src/trial.ts");
	const proto = ForumRuntime.prototype as unknown as { run: (this: object) => Promise<unknown> };
	const run = proto.run;
	proto.run = async function (this: object) {
		const self = this as { hooks?: unknown; o?: { outDir?: string }; outDir?: string; toolCalls?: unknown; mode?: string };
		const watched = new WeakSet<object>();
		const watch = (bus: unknown) => {
			if (typeof bus === "object" && bus !== null && !watched.has(bus)) {
				watched.add(bus);
				observeBus(bus, collector);
			}
		};
		// the bus may be created during run(): trap the assignment as well as observing the current one
		let bus = self.hooks;
		watch(bus);
		try {
			Object.defineProperty(this, "hooks", {
				configurable: true,
				enumerable: true,
				get: () => bus,
				set: (v: unknown) => {
					bus = v;
					watch(v);
				},
			});
		} catch {
			// a non-configurable field: the current bus is observed
		}
		try {
			return await run.call(this);
		} finally {
			const outDir = self.o?.outDir ?? self.outDir ?? null;
			const calls = self.toolCalls instanceof Map ? (self.toolCalls.values() as Iterable<{ tool: string; is_error: boolean }[]>) : null;
			if (self.mode === undefined || self.mode === "forum" || (self.o as { mode?: string } | undefined)?.mode === "forum") collector.trial(outDir, calls);
		}
	};
}
