// Runs golden scenarios in a child process and prints one JSON line per job: {"i": <job index>, "golden": <normalised>}
// or {"i": ..., "error": "..."}. golden.test.ts shards its runs over several of these processes: a trial is mostly
// single-threaded work in its own process (pi sessions, git), so separate processes use separate cores.
//
//   node test/golden/runner.ts '<json: [{"i": 0, "name": "smoke-forum", "seed": 7 | null}, ...]>' [concurrency]

import { disposeCapture, seededJitter } from "./harness.ts";
import { normalise } from "./normalise.ts";
import { SCENARIOS } from "./scenarios.ts";

export interface Job {
	i: number;
	name: string;
	/** The jitter seed, or null for none. */
	seed: number | null;
}

const jobs = JSON.parse(process.argv[2] ?? "[]") as Job[];
const concurrency = Number(process.argv[3] ?? 2);
let next = 0;
await Promise.all(
	Array.from({ length: Math.min(concurrency, jobs.length) }, async () => {
		for (let k = next++; k < jobs.length; k = next++) {
			const job = jobs[k]!;
			try {
				const s = SCENARIOS.find((x) => x.name === job.name);
				if (!s) throw new Error(`no scenario ${job.name}`);
				const c = await s.run(job.seed === null ? null : seededJitter(job.seed));
				const golden = normalise(s.name, c);
				disposeCapture(c);
				process.stdout.write(JSON.stringify({ i: job.i, golden }) + "\n");
			} catch (e) {
				process.stdout.write(JSON.stringify({ i: job.i, error: e instanceof Error ? (e.stack ?? e.message) : String(e) }) + "\n");
			}
		}
	}),
);
