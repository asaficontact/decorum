// Scripted forum trials of stream F's scripts and fixtures, for the integrated M4 build:
// - C-10: the `--faux smoke` scripts pass under base-1's defaults (team.min 3 included);
// - Q-M4-17 (F's part): the `--faux deadlock` scripts end `manager_done` with one `quiescent` event, and the smoke
//   scripts end before the wall clock under random combinations of base rule values;
// - W4.13: each of the 20 fixture rules raised through the bus in a real trial: every hook's notify applied, every
//   hook's unaccepted effect discarded (rule_error effect_not_accepted), and the refusals the base rules do not
//   produce elsewhere (member.resume, thread.close).
//
// PENDING until streams A to E are integrated (forum v2 tools, raise sites, schema 2 trace, set/ruleModes in
// RuntimeOptions). The integrator renames it to rules-behaviour-smoke.test.ts.

import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { HookName, RuleValue } from "../src/api.ts";
import { HOOKS } from "../src/api.ts";
import { DEADLOCK_SCRIPTS, SMOKE_SCRIPTS } from "../src/faux.ts";
import type { AgentScript, ScriptedCall, ScriptedTrial } from "../src/testing.ts";
import { call, runScriptedTrial, say } from "../src/testing.ts";
import { baseVersionDir, managerScript, memberScript, plan, planTask, versionWithFixtures, workThread } from "./helpers.ts";

const TRIAL_TIMEOUT_MS = 180_000;
const asScript = (s: unknown) => s as AgentScript;
const smoke = { manager: asScript(SMOKE_SCRIPTS.manager), members: { "*": asScript(SMOKE_SCRIPTS.members!["*"]) } };
const deadlock = { manager: asScript(DEADLOCK_SCRIPTS.manager), members: { "*": asScript(DEADLOCK_SCRIPTS.members!["*"]) } };

test("C-10: the smoke scripts pass under base-1's defaults: three members, three closed tasks, committed, valid", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const t = await runScriptedTrial({ versionDir: baseVersionDir(), ...smoke, instruction: "Write smoke files.", wallClockSec: 120 });
	assert.equal(t.summary.end_reason, "manager_done");
	assert.deepEqual([t.summary.valid, t.summary.validity, t.ruleErrors().length], [true, "valid", 0]);
	assert.deepEqual(t.eventsOf("member_spawned").map((e) => [e.member, e.role_card]).sort(), [["m1", "implementer"], ["m2", "implementer"], ["m3", "tester"]]);
	assert.deepEqual(t.eventsOf("task_closed").map((e) => e.task).sort(), ["K1", "K2", "K3"]);
	assert.equal(t.decisions({ effect: "refuse" }).length, 0, JSON.stringify(t.decisions()));
	for (const id of ["K1", "K2", "K3"]) assert.ok(existsSync(join(t.repo, `DECORUM_SMOKE_${id}.md`)), id);
	assert.equal(t.eventsOf("thread_closed").length, 3);
	// K3 depends on K1, but base-1's task.start is `any`: no start was refused
	assert.equal(t.decisions({ rule: "task.start" }).length, 0);
});

test("C-10: the smoke scripts under the leave commit policy leave the files uncommitted and still pass", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const t = await runScriptedTrial({ versionDir: baseVersionDir(), ...smoke, commitPolicy: "leave", wallClockSec: 120 });
	assert.equal(t.summary.end_reason, "manager_done");
	assert.equal(t.summary.validity, "valid");
});

test("Q-M4-17: the deadlock scripts end manager_done after exactly one quiescence wake", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const t = await runScriptedTrial({ versionDir: baseVersionDir(), ...deadlock, wallClockSec: 120 });
	assert.equal(t.summary.end_reason, "manager_done");
	assert.equal(t.eventsOf("quiescent").length, 1);
	assert.deepEqual(t.eventsOf("task_closed").map((e) => e.task).sort(), ["K1", "K2", "K3"]);
	const quiescent = t.eventsOf("quiescent")[0]!;
	const release = t.eventsOf("post").find((e) => String((e.post as { text?: string }).text ?? "").includes("RELEASE"))!;
	assert.ok(release.seq > quiescent.seq, "the manager released the members only after the quiescence wake");
});

/** Base rule values to draw from (P1 03 section 9 value lists); seeded so a failure is reproducible. */
const DRAWS: { readonly [key: string]: readonly RuleValue[] } = {
	"forum.manager.edits": [false, true],
	"forum.team.min": [0, 3],
	"forum.team.max": [null, 6, 3],
	"forum.team.max_live": [1, 2, 4],
	"forum.team.spawn": ["on_assign", "upfront"],
	"forum.plan.amend": ["manager", "propose", "any"],
	"forum.task.assign": ["manager", "self_claim"],
	"forum.task.start": ["any", "deps_done"],
	"forum.task.close": ["self", "evidence", "manager"],
	"forum.task.files": ["none", "owned"],
	"forum.thread.create": ["manager", "request", "open"],
	"forum.thread.read": ["all", "participants"],
	"forum.thread.post": ["all", "participants"],
	"forum.member.idle": ["quiet", "tell_manager"],
	"forum.trial.end": ["manager", "all_tasks_closed"],
	"forum.role.tools": ["enforce", "ignore"],
	"thread_types.work.thread.join": ["assigned", "request", "open"],
	"thread_types.work.thread.notify": ["all", "mentions", "digest"],
	"thread_types.work.thread.tools": ["inherit", "no_edit"],
	"thread_types.work.thread.max_members": [null, 1],
	"thread_types.general.thread.notify": ["all", "mentions", "digest"],
};

function mulberry32(seed: number): () => number {
	return () => {
		seed = (seed + 0x6d2b79f5) | 0;
		let x = Math.imul(seed ^ (seed >>> 15), 1 | seed);
		x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
		return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
	};
}

// The full property is 200 combinations (06 Q-M4-17); the default here is 20 to fit the suite's time on one machine
// (DECORUM_PROPERTY_RUNS=200 runs it in full; 06-test-plan.md, M4 deviations).
const RUNS = Number(process.env.DECORUM_PROPERTY_RUNS ?? 20);

test(`Q-M4-17: for ${RUNS} random combinations of base rule values the smoke trial ends before the wall clock`, { timeout: RUNS * 120_000 }, async () => {
	const rand = mulberry32(20261202);
	for (let i = 0; i < RUNS; i++) {
		const set: { [key: string]: RuleValue } = {};
		for (const [k, values] of Object.entries(DRAWS)) set[k] = values[Math.floor(rand() * values.length)]!;
		const t = await runScriptedTrial({ versionDir: baseVersionDir(), set, ...smoke, wallClockSec: 300 });
		assert.ok(!String(t.summary.end_reason).startsWith("limits."), `run ${i} ${JSON.stringify(set)} hit ${t.summary.end_reason}`);
		assert.deepEqual(t.ruleErrors(), [], `run ${i} ${JSON.stringify(set)}`);
	}
});

// ---------------------------------------------------------------- W4.13: every fixture through the bus

const FIXTURE_KEYS = HOOKS.map((h) => `fx.${h.replace(".", "_")}`);
const allFixtures = (value: (hook: HookName) => string) => Object.fromEntries(HOOKS.map((h, i) => [FIXTURE_KEYS[i]!, value(h)]));

/**
 * A scenario that raises all 20 hooks: trial.start (auto), plan.submit, task.assign, task.start, member.spawn,
 * thread.create and thread.join (the plan's work thread), plan.amend (the manager adds a task), thread.read (m1 reads
 * T1), thread.post and message.route (posts), tool.call / tool.result / usage.update (every call), clock.tick (m1 runs
 * a 31-second command), member.idle (m2's first turn ends with its task open), task.close, member.resume (the
 * manager mentions the idle m1), thread.close and trial.end.
 */
function scenario() {
	const manager = managerScript({
		plan: plan([planTask("m1"), planTask("m2")], ["m1", "m2"], [workThread("K1")]),
		settle: ["K1", "K2"],
		after: [
			call("amend_plan", { add_tasks: [planTask(null, { title: "Later" })] }),
			call("post", { thread: "T1", text: "@m1 thanks for K1." }),
			call("close_thread", { thread: "T2", summary: "Done." }),
		],
		waitsMax: 30,
	});
	const m1 = memberScript((): ScriptedCall[] => [
		{ tool: "read_thread", input: { thread: "T1" } },
		{ tool: "post", input: { thread: "T2", text: "Working on K1." } },
		{ tool: "bash", input: { command: "sleep 31 && echo slept" } },
	]);
	const m2: AgentScript = (t) => {
		const brief = /\[brief\] Task (K\d+)/.exec(t.seen);
		if (brief === null) return say("No task.");
		if (t.step === 0) return say("Thinking first.");
		if (!t.made.some((c) => c.tool === "close_task")) return call("close_task", { task: brief[1]!, summary: "Done.", evidence: "$ true\nnothing to check here" });
		return say("Done.");
	};
	return { manager, members: { m1, m2 } };
}

async function fixtureTrial(values: { [key: string]: string }): Promise<ScriptedTrial> {
	const dir = versionWithFixtures(values);
	return runScriptedTrial({ versionDir: dir, set: { "forum.team.min": 0 }, ...scenario(), wallClockSec: 150 });
}

test("W4.13: with every fixture on notify, each hook but message.route notifies through the bus (message.route: route)", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const t = await fixtureTrial(allFixtures((h) => (h === "message.route" ? "route" : "notify")));
	const notified = new Set(t.eventsOf("notification").map((e) => e.rule as string));
	const missing = HOOKS.filter((h) => h !== "message.route" && !notified.has(`fx.${h.replace(".", "_")}`));
	assert.deepEqual(missing, [], "hooks whose fixture never notified (not raised in the scenario?)");
	assert.ok(t.eventsOf("notification").filter((e) => e.hook === "tool.result" || e.hook === "usage.update").every((e) => e.queued === true), "F-24a: queued, never delivered");
});

test("W4.13: with every fixture on an effect its hook does not accept, each hook's effect is discarded (effect_not_accepted)", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const t = await fixtureTrial(allFixtures(() => "wrong"));
	const discarded = new Set(t.ruleErrors().filter((e) => e.code === "effect_not_accepted").map((e) => e.rule));
	assert.deepEqual(FIXTURE_KEYS.filter((k) => !discarded.has(k)), []);
	assert.deepEqual([t.summary.valid, t.summary.validity], [false, "rule_invalid"]);
});

test("W4.13: defer on every hook: applied where accepted (a member's action), discarded elsewhere", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const t = await fixtureTrial(allFixtures(() => "defer"));
	assert.ok(t.decisions({ effect: "defer" }).length > 0);
	const discarded = new Set(t.ruleErrors().filter((e) => e.code === "effect_not_accepted").map((e) => e.hook));
	for (const h of ["trial.end", "task.start", "member.spawn", "thread.read", "thread.post", "tool.call", "tool.result", "usage.update"] as const) assert.ok(discarded.has(h), h);
});

test("W4.13: refuse on the after hooks and notify on message.route are discarded", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const after = ["trial.start", "member.idle", "tool.result", "usage.update", "clock.tick"];
	const t = await fixtureTrial(allFixtures((h) => (h === "message.route" ? "notify" : after.includes(h) ? "refuse" : "allow")));
	const discarded = new Set(t.ruleErrors().filter((e) => e.code === "effect_not_accepted").map((e) => e.hook));
	assert.deepEqual([...after, "message.route"].filter((h) => !discarded.has(h as HookName)), []);
});

for (const hook of ["member.resume", "thread.close"] as const) {
	test(`W4.13: ${hook} refused through the bus`, { timeout: TRIAL_TIMEOUT_MS }, async () => {
		const t = await fixtureTrial(allFixtures((h) => (h === hook ? "refuse" : "allow")));
		assert.ok(t.decisions({ rule: `fx.${hook.replace(".", "_")}`, effect: "refuse", hook }).length >= 1, JSON.stringify(t.decisions()));
	});
}
