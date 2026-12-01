// Q-M4-13 (W4.9, with the integrator): across the suite, every (hook, effect) pair the hook table accepts was applied
// at least once and every pair it does not accept was discarded at least once; every value of every rule and
// kernel option was in force in some trial; every tool's error path ran; every schema 2 event kind was written; no
// hook in contracts/hook-status.md is still "declared" only. The lists come from api.ts, hook-effects.json, the
// v000-base rules, the kernel options, trace.schema.json and hook-status.md (test/coverage-report.ts requirements),
// so adding a hook, value or event kind without a test fails it. test/coverage-trials.test.ts holds the trials that
// cover what no other test does in a real forum trial.
//
// It reads a collection of the whole suite (test/coverage-preload.ts), so it is not in the runtime glob
// (`test/!(coverage).test.ts`): test_all.sh runs the runtime suite with collection on, then this file as the
// `coverage` suite with DECORUM_COVERAGE_DIR_DONE set to that collection, so the suite runs once. Run alone (no
// DECORUM_COVERAGE_DIR_DONE), it runs the suite in a child with collection on, which takes as long as the suite;
// `node test/coverage-report.ts --run` does the same and prints the report.

import assert from "node:assert/strict";
import { test } from "node:test";
import { gaps, missing, readCoverage, report, requirements, runSuiteWithCoverage } from "./coverage-report.ts";

const SUITE_TIMEOUT_MS = 60 * 60 * 1000;

test("Q-M4-13: the suite covers every (hook, effect) pair, rule and option value, tool error path and trace event kind", { timeout: SUITE_TIMEOUT_MS }, () => {
	let dir = process.env.DECORUM_COVERAGE_DIR_DONE;
	if (dir === undefined || dir === "") {
		const run = runSuiteWithCoverage();
		assert.equal(run.status, 0, `the suite failed under collection:\n${run.output.slice(-4000)}`);
		dir = run.dir;
	}
	const coverage = readCoverage(dir);
	const req = requirements();
	assert.ok(coverage.trials > 0, "no forum trial was observed");
	const m = missing(coverage, req);
	assert.equal(gaps(m), 0, report(coverage, req));
});
