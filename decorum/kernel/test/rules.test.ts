// The trial limits (K-3) and the forum's thread store. From M4 the base-0 rulebook parser (rulebook.ts
// parseRulebook, loadRulebook, withBudget, describeRules) is gone with v000-base0 (W4.14): a version's rulebook is
// read and checked by registry.ts (test/registry.test.ts, R-17 to R-22), the budget flags are `--set` aliases
// (test/cli.test.ts, R-25), and the rules are v000-base's (their own tests, test/rules-behaviour.test.ts).

import assert from "node:assert/strict";
import { test } from "node:test";
import { checkBudget } from "../src/limits.ts";
import type { TrialState } from "../src/limits.ts";
import { Forum, ForumError } from "../src/forum.ts";
import { BASE_RULEBOOK } from "../src/rulebook.ts";

test("limits: dollars and wall clock stop the trial (a legacy budget or a forum v2 limits section)", () => {
	const s: TrialState = { costUsd: 10, startedAtMs: 0, nowMs: 1000, liveWorkers: 0, totalWorkers: 0 };
	const d = checkBudget(BASE_RULEBOOK, s);
	assert.equal(d.ok, false);
	assert.equal(!d.ok && d.rule, "budget.usd_per_trial");
	assert.equal(!d.ok && d.terminate, true);
	const t = checkBudget(BASE_RULEBOOK, { ...s, costUsd: 0, nowMs: 9000 * 1000 });
	assert.equal(!t.ok && t.rule, "budget.wall_clock_sec");
	assert.deepEqual(checkBudget(BASE_RULEBOOK, { ...s, costUsd: 9.99 }), { ok: true });
	const v2 = { limits: { usd_per_trial: 4, wall_clock_sec: null } };
	assert.equal(!checkBudget(v2, { ...s, costUsd: 4 }).ok && (checkBudget(v2, { ...s, costUsd: 4 }) as { rule: string }).rule, "budget.usd_per_trial");
	assert.deepEqual(checkBudget(v2, { ...s, costUsd: 3, nowMs: 1e12 }), { ok: true }, "a null wall clock is no limit");
});

test("the forum numbers threads and posts, keeps each thread's type and tasks, and refuses posts to a closed or unknown thread", () => {
	const f = new Forum();
	const g = f.openThread("kernel", "general", "everyone", { type: "general" });
	const t = f.openThread("manager", "Fix parser", "tests pass", { type: "work", tasks: ["K1"] });
	assert.deepEqual([g.id, t.id], ["T1", "T2"]);
	assert.equal(f.thread("T2").type, "work");
	assert.deepEqual(f.thread("T2").tasks, ["K1"]);
	assert.equal(f.post("T2", "m1", "done").id, "P1");
	assert.equal(f.post("T1", "manager", "hello @m1").id, "P2");
	assert.deepEqual(f.posts("T2").map((p) => [p.id, p.author, p.text]), [["P1", "m1", "done"]]);
	f.closeThread("T2", "merged");
	assert.throws(() => f.post("T2", "m1", "late"), ForumError);
	assert.throws(() => f.thread("T9"), /No thread "T9"/);
});
