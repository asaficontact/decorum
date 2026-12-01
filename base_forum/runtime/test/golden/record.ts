// (Re-)record golden traces. The normal test run never records; this script does, and only when asked:
//
//   cd base_forum/runtime
//   GOLDEN_RECORD=1 node test/golden/record.ts            # every group that is not pinned (today: forum)
//   GOLDEN_RECORD=1 node test/golden/record.ts forum      # one group (golden file)
//
// A group's golden file is rewritten whole, from one fresh run of each of its scenarios (scenarios.ts), with no jitter.
// It refuses any group whose file is listed in PINNED: the comparison-mode goldens (single, vote, peer-review) were
// recorded and pinned once, at M0, and are never re-recorded (W0.6). Forum goldens are re-recorded once, at M4 (W4.22).
//
// `--pin` (M0 only) also adds the SHA-256 of each recorded comparison-mode file to PINNED; it refuses a group already
// pinned, so it cannot be used to re-pin.

import type { Mode } from "../../src/runtime.ts";
import { disposeCapture } from "./harness.ts";
import { normalise } from "./normalise.ts";
import { GROUPS, SCENARIOS } from "./scenarios.ts";
import { assertRecordable, pin, PINNED_GROUPS, readPinned, goldenFileName, writeGoldenFile } from "./store.ts";

async function main(args: string[]): Promise<number> {
	if (process.env.GOLDEN_RECORD !== "1") {
		process.stderr.write("record.ts writes golden files; set GOLDEN_RECORD=1 to confirm.\n");
		return 2;
	}
	const doPin = args.includes("--pin");
	const named = args.filter((a) => a !== "--pin") as Mode[];
	for (const g of named) if (!GROUPS.includes(g)) throw new Error(`Unknown group "${g}"; groups: ${GROUPS.join(", ")}.`);
	const pinned = readPinned();
	const groups = named.length ? named : GROUPS.filter((g) => !pinned.has(goldenFileName(g)));
	for (const g of groups) assertRecordable(g);
	for (const group of groups) {
		const goldens = [];
		for (const s of SCENARIOS.filter((x) => x.group === group)) {
			const t0 = Date.now();
			const c = await s.run(null);
			goldens.push(normalise(s.name, c));
			disposeCapture(c);
			process.stdout.write(`recorded ${s.name} (${Date.now() - t0} ms)\n`);
		}
		process.stdout.write(`wrote ${writeGoldenFile(group, goldens)}\n`);
		if (doPin && PINNED_GROUPS.includes(group)) {
			pin(group);
			process.stdout.write(`pinned ${goldenFileName(group)}\n`);
		}
	}
	return 0;
}

main(process.argv.slice(2)).then(
	(code) => process.exit(code),
	(e: unknown) => {
		process.stderr.write(`record.ts: ${e instanceof Error ? e.message : String(e)}\n`);
		process.exit(1);
	},
);
