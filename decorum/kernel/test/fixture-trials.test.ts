// W4.1: the contract fixture trials regenerated from the real kernel keep what the committed ones hold.
// Runs the two scripted scenarios on v900-fixture (test/fixture-trials.ts), builds `trial-decisions/`,
// `trial-rule-error/` and `trial-failed/` in a scratch folder, and compares each with the committed folder under
// decorum/evolver/contracts/fixtures/: layout, event kinds and counts, every field, the rule decisions and the double
// refusal, the by_hook effect counts, validity, the rule error and the identity fields (fixtureProblems). A failure
// means the kernel no longer produces the frozen fixtures: regenerate them by the contract change procedure
// (`node --import ./test/isolate-git.ts test/fixture-trials.ts write`, contracts/CHANGELOG.md).

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { tempDir } from "./helpers.ts";
import { faultyV900, FIXTURES_DIR, fixtureProblems, REGENERATED, regenerate, V900_DIR } from "./fixture-trials.ts";

const TIMEOUT_MS = 180_000;

test("W4.1: the regenerated fixture trials keep the committed fixtures' invariants", { timeout: TIMEOUT_MS }, async () => {
	const out = tempDir("decorum-fixture-trials-");
	await regenerate(out);
	for (const name of REGENERATED) assert.deepEqual(fixtureProblems(join(out, name), join(FIXTURES_DIR, name)), [], name);
});

test("W4.1: the decisions trial holds the double refusal, the deferral, the notification and the routing change; the rule-error trial its rule error", () => {
	const lines = (n: string) =>
		readFileSync(join(FIXTURES_DIR, n, "agent/decorum/forum.jsonl"), "utf8")
			.split("\n")
			.filter((l) => l.trim() !== "")
			.map((l) => JSON.parse(l) as { [k: string]: unknown });
	const summary = (n: string) => JSON.parse(readFileSync(join(FIXTURES_DIR, n, "agent/decorum/summary.json"), "utf8")) as { [k: string]: unknown };
	const d = lines("trial-decisions");
	const pick = (e: { [k: string]: unknown }) => [e.kind, e.rule, e.value, e.hook, e.effect, e.also_refused ?? null];
	assert.deepEqual(
		d.filter((e) => ["decision", "notification", "routing"].includes(e.kind as string)).map(pick).sort(),
		[
			["decision", "plan.amend", "propose", "plan.amend", "defer", []],
			["decision", "task.close", "self", "task.close", "refuse", ["task.verify"]],
			["notification", "member.idle", "tell_manager", "member.idle", "notify", null],
			["routing", "thread.notify", "mentions", "message.route", "route", null],
		].sort(),
	);
	const rules = summary("trial-decisions").rules as { [k: string]: { by_hook: { [h: string]: { refuse: number } } } };
	assert.equal(rules["task.close"]!.by_hook["task.close"]!.refuse, 1);
	assert.equal(rules["task.verify"]!.by_hook["task.close"]!.refuse, 1);
	assert.deepEqual([summary("trial-decisions").valid, summary("trial-decisions").validity, summary("trial-decisions").rule_errors], [true, "valid", 0]);
	const errors = lines("trial-rule-error").filter((e) => e.kind === "rule_error");
	assert.deepEqual(errors.map((e) => [e.rule, e.hook, e.code]), [["task.verify", "task.close", "threw"]]);
	assert.deepEqual([summary("trial-rule-error").valid, summary("trial-rule-error").validity, summary("trial-rule-error").rule_errors], [false, "rule_invalid", 1]);
	// trial-failed is trial-decisions with reward 0
	assert.equal(readFileSync(join(FIXTURES_DIR, "trial-failed/agent/decorum/forum.jsonl"), "utf8"), readFileSync(join(FIXTURES_DIR, "trial-decisions/agent/decorum/forum.jsonl"), "utf8"));
	assert.equal(JSON.parse(readFileSync(join(FIXTURES_DIR, "trial-failed/verifier/reward.json"), "utf8")).reward, 0);
});

test("W4.1: the rule-error trial's version differs from v900-fixture by the one injected line of task.verify.ts", () => {
	const faulty = faultyV900();
	const files = (dir: string) => readdirSync(join(dir, "rules")).sort();
	assert.deepEqual(files(faulty), files(V900_DIR));
	for (const f of files(V900_DIR)) {
		const a = readFileSync(join(V900_DIR, "rules", f), "utf8").split("\n");
		const b = readFileSync(join(faulty, "rules", f), "utf8").split("\n");
		if (f !== "task.verify.ts") assert.deepEqual(b, a, f);
		else {
			const added = b.filter((l) => !a.includes(l));
			assert.equal(b.length, a.length + 1);
			assert.deepEqual(added.map((l) => l.trim()), ["const evidence = event.evidence.trim(); // FAULT injected for the fixture trial-rule-error: evidence may be null"]);
		}
	}
	for (const f of ["rulebook.yaml", "manifest.json"]) assert.equal(readFileSync(join(faulty, f), "utf8"), readFileSync(join(V900_DIR, f), "utf8"), f);
});
