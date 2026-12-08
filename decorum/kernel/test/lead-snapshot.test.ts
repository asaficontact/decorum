// EXPERIMENT ONLY (branch experiment/adversarial-v2-lead): lead mode with the adversary feature off is byte-identical
// to origin/main's kernel 575132d1. test/golden/lead-smoke.snapshot.json was recorded there (test/golden/lead_snapshot.ts)
// before any lead adversary code existed; this runs the same two faux lead trials on this kernel, flags absent.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { SNAPSHOT_FILE, SNAPSHOT_FORMAT, SNAPSHOT_SCENARIOS, snapshotScenario } from "./golden/lead_snapshot.ts";

const KERNEL = join(import.meta.dirname, "..");
const VERSION_DIR = join(KERNEL, "..", "evolver_prompt", "versions", "v001-lead-base");
const stored = JSON.parse(readFileSync(SNAPSHOT_FILE, "utf8")) as { format: string; recorded_on_kernel: string; scenarios: Record<string, unknown> };

test("the lead snapshot was recorded on kernel 575132d1 (origin/main, lead mode)", () => {
	assert.equal(stored.format, SNAPSHOT_FORMAT);
	assert.match(stored.recorded_on_kernel, /^575132d1/);
	assert.deepEqual(Object.keys(stored.scenarios), [...SNAPSHOT_SCENARIOS]);
});

for (const scenario of SNAPSHOT_SCENARIOS) {
	test(`lead feature off, scenario ${scenario}: summary, sessions, system prompts, tools, runtime.log and repo match 575132d1`, () => {
		const now = snapshotScenario(KERNEL, VERSION_DIR, scenario);
		assert.equal(JSON.stringify(now, null, 2), JSON.stringify(stored.scenarios[scenario], null, 2));
	});
}
