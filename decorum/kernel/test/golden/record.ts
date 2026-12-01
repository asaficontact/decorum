// (Re-)record golden traces. The normal test run never records; this script does, and only when asked:
//
//   cd decorum/kernel
//   GOLDEN_RECORD=1 node test/golden/record.ts            # every group that is not pinned (today: forum)
//   GOLDEN_RECORD=1 node test/golden/record.ts forum      # one group (golden file)
//
// A group's golden file is rewritten whole, from one fresh run of each of its scenarios (scenarios.ts), with no jitter.
// It refuses any group whose file is listed in PINNED: the comparison-mode goldens (single, vote, peer-review) were
// recorded and pinned once, at M0, and are never re-recorded (W0.6). Forum goldens are re-recorded once, at M4 (W4.22).
//
// `--pin` (M0 only) also adds the SHA-256 of each recorded comparison-mode file to PINNED; it refuses a group already
// pinned, so it cannot be used to re-pin.
//
// `--keep-equivalent` (lock_kernel.sh) leaves a group's file untouched when it already holds exactly the group's
// scenarios and each of them compares equal (golden.test.ts's comparer) to the fresh run. A forum trial interleaves its
// agents differently from run to run, so a re-recording of unchanged behaviour is rarely the same bytes; without this
// flag every lock would leave a changed golden behind and refuse (lock_kernel.sh step 4).

import type { Mode } from "../../src/trial.ts";
import { compare } from "./compare.ts";
import { disposeCapture } from "./harness.ts";
import { normalise, type Golden } from "./normalise.ts";
import { GROUPS, SCENARIOS } from "./scenarios.ts";
import { assertRecordable, pin, PINNED_GROUPS, readGoldenFile, readPinned, goldenFileName, writeGoldenFile } from "./store.ts";

/** The differences between a group's committed golden file and a fresh recording of it (empty: equivalent). */
function differences(group: Mode, fresh: Golden[]): string[] {
	const file = readGoldenFile(group);
	if (file === null) return [`${goldenFileName(group)} does not exist`];
	const names = fresh.map((g) => g.scenario);
	const old = Object.keys(file.scenarios);
	if (old.length !== names.length || !names.every((n) => old.includes(n))) return [`scenarios differ: ${old.join(", ")} / ${names.join(", ")}`];
	return fresh.flatMap((g) => compare(file.scenarios[g.scenario]!, g).map((d) => `${g.scenario}: ${d}`));
}

async function main(args: string[]): Promise<number> {
	if (process.env.GOLDEN_RECORD !== "1") {
		process.stderr.write("record.ts writes golden files; set GOLDEN_RECORD=1 to confirm.\n");
		return 2;
	}
	const doPin = args.includes("--pin");
	const keepEquivalent = args.includes("--keep-equivalent");
	if (doPin && keepEquivalent) throw new Error("--pin and --keep-equivalent cannot be combined.");
	const named = args.filter((a) => a !== "--pin" && a !== "--keep-equivalent") as Mode[];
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
		if (keepEquivalent) {
			const diffs = differences(group, goldens);
			if (diffs.length === 0) {
				process.stdout.write(`kept ${goldenFileName(group)}: every scenario compares equal to the fresh run\n`);
				continue;
			}
			process.stdout.write(`${goldenFileName(group)} differs from the fresh run (${diffs.length} difference(s)); first: ${diffs[0]!.slice(0, 400)}\n`);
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
