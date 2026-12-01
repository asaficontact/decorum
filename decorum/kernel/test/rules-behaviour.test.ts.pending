// Q-M4-15 (and Q-M4-19's `role.tools`, Q-M4-21): the successor of rules-behaviour.test.ts for v000-base (base-1).
// For each built-in rule BR-1 to BR-19, one runtime-level paired test: the same scripted action is refused, deferred,
// rerouted or notified under one value, with the rule key in the trace, and proceeds under the other. The mutation
// test (test/mutation.test.ts.pending) replaces each rule file with allow-only handlers and requires its paired test
// to fail, so the kernel holds no rule logic.
//
// Test names are `rules behaviour: <rule key>` or `rules behaviour: <rule key> (<variant>)`; the mutation test
// selects them by that pattern. The version folder is DECORUM_TEST_VERSION_DIR (the mutation test's copy), else
// v000-base. Every trial sets `forum.team.min=0` except team.min's own, so a test needs only the members it uses.
//
// PENDING until the integrated M4 build (streams B, C, D: forum v2 tools, raise sites, schema 2 trace; stream A:
// `set`/`ruleModes` in RuntimeOptions, see src/faux.ts scriptedRuntimeOptions). The integrator deletes the legacy
// rules-behaviour.test.ts and renames this file to it. Thread ids assume T1 = the auto-opened general thread and
// plan threads T2, T3, ... in plan order (P-2, auto_open); task ids K1, K2, ... in plan order.

import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { HookName, RuleValue } from "../src/api.ts";
import type { AgentScript, ScriptedTrial, ScriptedTrialOptions } from "../src/testing.ts";
import { call, runScriptedTrial, say } from "../src/testing.ts";
import { baseVersionDir, call as hcall, managerScript, memberScript, plan, planTask, runTrial, say as hsay, versionWithFixtures, workThread } from "./helpers.ts";

const TRIAL_TIMEOUT_MS = 180_000;

async function trial(set: { [key: string]: RuleValue }, manager: AgentScript, members: { [name: string]: AgentScript } = {}, extra: Partial<ScriptedTrialOptions> = {}): Promise<ScriptedTrial> {
	return runScriptedTrial({ versionDir: baseVersionDir(), set: { "forum.team.min": 0, ...set }, manager, members, wallClockSec: 90, ...extra });
}

const keyed = (t: ScriptedTrial, rule: string, effect?: "refuse" | "defer" | "notify" | "route", hook?: HookName) =>
	t.decisions({ rule, ...(effect !== undefined ? { effect } : {}), ...(hook !== undefined ? { hook } : {}) });
/** Also counts a rule named in `also_refused` / `also_deferred` of another rule's decision. */
const named = (t: ScriptedTrial, rule: string) =>
	t.events.filter((e) => (e.kind === "decision" || e.kind === "notification" || e.kind === "routing") && (e.rule === rule || ((e.also_refused as string[] | undefined) ?? []).includes(rule) || ((e.also_deferred as string[] | undefined) ?? []).includes(rule)));

function blockedThenProceeds(t1: ScriptedTrial, t2: ScriptedTrial, rule: string, effect: "refuse" | "defer" | "notify" | "route", hook: HookName) {
	assert.ok(keyed(t1, rule, effect, hook).length >= 1, `${rule}: expected a ${effect} on ${hook}; decisions: ${JSON.stringify(t1.decisions())}`);
	assert.deepEqual(named(t2, rule), [], `${rule}: the other value lets the same action proceed`);
	for (const t of [t1, t2]) assert.deepEqual(t.ruleErrors(), [], "no rule error");
}

// ---------------------------------------------------------------- forum-scoped rules (BR-1 to BR-13)

test("rules behaviour: manager.edits", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ before: [call("write", { path: "NOTE.md", content: "by the manager\n" })] });
	const [no, yes] = [await trial({ "forum.manager.edits": false }, manager), await trial({ "forum.manager.edits": true }, manager)];
	blockedThenProceeds(no, yes, "manager.edits", "refuse", "tool.call");
	assert.ok(!existsSync(join(no.repo, "NOTE.md")) && existsSync(join(yes.repo, "NOTE.md")));
});

test("rules behaviour: team.min", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager: AgentScript = () => say("Done.");
	const [three, zero] = [await trial({ "forum.team.min": 3 }, manager), await trial({ "forum.team.min": 0 }, manager)];
	blockedThenProceeds(three, zero, "team.min", "refuse", "trial.end");
	assert.equal(zero.summary.end_reason, "manager_done");
	assert.equal(three.summary.end_reason, "manager_wake_limit");
});

test("rules behaviour: team.max", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1"), planTask("m2")], ["m1", "m2"]) });
	const members = { "*": memberScript() };
	const [one, none] = [await trial({ "forum.team.max": 1 }, manager, members), await trial({ "forum.team.max": null }, manager, members)];
	blockedThenProceeds(one, none, "team.max", "refuse", "plan.submit");
	assert.equal(one.eventsOf("plan_submitted").length, 0);
	assert.equal(none.eventsOf("plan_submitted").length, 1);
});

test("rules behaviour: team.max_live", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1"), planTask("m2")], ["m1", "m2"]) });
	const members = { "*": memberScript() };
	const [one, four] = [await trial({ "forum.team.max_live": 1 }, manager, members), await trial({ "forum.team.max_live": 4 }, manager, members)];
	blockedThenProceeds(one, four, "team.max_live", "refuse", "member.spawn");
	// the refused member starts when m1's place frees
	assert.equal(one.eventsOf("task_closed").length, 2);
	assert.equal(one.summary.peak_live_members, 1);
});

test("rules behaviour: plan.amend", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1")], ["m1"]), settle: ["K1"] });
	const members = { m1: memberScript(() => [{ tool: "propose_task", input: { title: "Extra", goal: "More work.", depends_on: [], files: [] } }]) };
	const [mgr, any] = [await trial({ "forum.plan.amend": "manager" }, manager, members), await trial({ "forum.plan.amend": "any" }, manager, members)];
	blockedThenProceeds(mgr, any, "plan.amend", "refuse", "plan.amend");
	assert.equal(any.eventsOf("plan_amended").length, 1);
});

test("rules behaviour: plan.amend (propose)", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1")], ["m1"]), settle: ["K1"] });
	const members = { m1: memberScript(() => [{ tool: "propose_task", input: { title: "Extra", goal: "More work.", depends_on: [], files: [] } }]) };
	const t = await trial({ "forum.plan.amend": "propose" }, manager, members);
	assert.ok(keyed(t, "plan.amend", "defer", "plan.amend").length >= 1);
	assert.equal(t.eventsOf("request_opened").length, 1);
	assert.equal(t.eventsOf("plan_amended").length, 1, "approved by the manager, then amended");
});

test("rules behaviour: task.assign", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const p = plan([planTask("m1"), planTask(null)], ["m1"]);
	const members = { m1: memberScript(() => [{ tool: "claim_task", input: { task: "K2" } }]) };
	const mgr = await trial({ "forum.task.assign": "manager" }, managerScript({ plan: p, settle: ["K1"] }), members);
	const claim = await trial({ "forum.task.assign": "self_claim" }, managerScript({ plan: p, settle: ["K1", "K2"] }), members);
	blockedThenProceeds(mgr, claim, "task.assign", "refuse", "task.assign");
	assert.ok(claim.eventsOf("task_assigned").some((e) => e.task === "K2" && e.claim === true && e.assignee === "m1"));
});

test("rules behaviour: task.start", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1"), planTask("m2", { depends_on: ["K1"] })], ["m1", "m2"]) });
	const members = { "*": memberScript() };
	const [deps, any] = [await trial({ "forum.task.start": "deps_done" }, manager, members), await trial({ "forum.task.start": "any" }, manager, members)];
	blockedThenProceeds(deps, any, "task.start", "refuse", "task.start");
	const started = (t: ScriptedTrial) => t.eventsOf("task_started").map((e) => e.task);
	const closedK1 = deps.eventsOf("task_closed").find((e) => e.task === "K1")!.seq;
	assert.ok(deps.eventsOf("task_started").find((e) => e.task === "K2")!.seq > closedK1, "K2 starts after K1 closes");
	assert.deepEqual(started(any).sort(), ["K1", "K2"]);
});

/** A member that closes without evidence first, then with evidence if refused. */
const closeWithoutEvidence: AgentScript = (t) => {
	const brief = /\[brief\] Task (K\d+)/.exec(t.seen);
	if (brief === null) return say("No task.");
	const task = brief[1]!;
	const tries = t.made.filter((c) => c.tool === "close_task").length;
	if (tries === 0) return call("close_task", { task, summary: "Done." });
	if (tries === 1 && t.lastResults.some((r) => r.tool === "close_task" && r.isError))
		return call("close_task", { task, summary: "Done.", evidence: "$ npm test\n12 passing, 0 failing" });
	return say("Done.");
};

test("rules behaviour: task.close", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1")], ["m1"]) });
	const [ev, self] = [await trial({ "forum.task.close": "evidence" }, manager, { m1: closeWithoutEvidence }), await trial({ "forum.task.close": "self" }, manager, { m1: closeWithoutEvidence })];
	blockedThenProceeds(ev, self, "task.close", "refuse", "task.close");
	assert.equal(ev.eventsOf("task_closed").length, 1, "closed on the second try, with evidence");
});

test("rules behaviour: task.close (manager)", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const t = await trial({ "forum.task.close": "manager" }, managerScript({ plan: plan([planTask("m1")], ["m1"]) }), { m1: memberScript() });
	assert.ok(keyed(t, "task.close", "defer", "task.close").length >= 1);
	assert.equal(t.eventsOf("task_closed").length, 1, "closed once the manager approved");
});

test("rules behaviour: task.files", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1", { files: ["a.txt"] })], ["m1"]) });
	const members = { m1: memberScript(() => [{ tool: "write", input: { path: "b.txt", content: "outside\n" } }]) };
	const [owned, none] = [await trial({ "forum.task.files": "owned" }, manager, members), await trial({ "forum.task.files": "none" }, manager, members)];
	blockedThenProceeds(owned, none, "task.files", "refuse", "tool.call");
	assert.ok(!existsSync(join(owned.repo, "b.txt")) && existsSync(join(none.repo, "b.txt")));
});

test("rules behaviour: thread.create", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1")], ["m1"]) });
	const members = { m1: memberScript(() => [{ tool: "open_thread", input: { type: "work", title: "Side", goal: "A side discussion." } }]) };
	const [mgr, open] = [await trial({ "forum.thread.create": "manager" }, manager, members), await trial({ "forum.thread.create": "open" }, manager, members)];
	blockedThenProceeds(mgr, open, "thread.create", "refuse", "thread.create");
	assert.equal(open.eventsOf("thread_opened").length, mgr.eventsOf("thread_opened").length + 1);
});

test("rules behaviour: thread.create (request)", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const members = { m1: memberScript(() => [{ tool: "open_thread", input: { type: "work", title: "Side", goal: "A side discussion." } }]) };
	const t = await trial({ "forum.thread.create": "request" }, managerScript({ plan: plan([planTask("m1")], ["m1"]) }), members);
	assert.ok(keyed(t, "thread.create", "defer", "thread.create").length >= 1);
	assert.ok(t.eventsOf("thread_opened").some((e) => (e.thread as { title?: string }).title === "Side"), "opened once approved");
});

/** A member whose first two turns end with its task open (idle turns 1 and 2), then closes. */
const idleTwice: AgentScript = (t) => {
	const brief = /\[brief\] Task (K\d+)/.exec(t.seen);
	if (brief === null) return say("No task.");
	if (t.step < 2) return say(`Still thinking about ${brief[1]} (${t.step + 1}).`);
	if (!t.made.some((c) => c.tool === "close_task")) return call("close_task", { task: brief[1]!, summary: "Done.", evidence: "$ true\nnothing to check" });
	return say("Done.");
};

test("rules behaviour: member.idle", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1")], ["m1"]) });
	const [tell, quiet] = [await trial({ "forum.member.idle": "tell_manager" }, manager, { m1: idleTwice }), await trial({ "forum.member.idle": "quiet" }, manager, { m1: idleTwice })];
	blockedThenProceeds(tell, quiet, "member.idle", "notify", "member.idle");
	assert.deepEqual(keyed(tell, "member.idle", "notify")[0]!.recipients, ["manager"]);
});

test("rules behaviour: trial.end", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask(null)], []), settle: [] });
	const [all, mgr] = [await trial({ "forum.trial.end": "all_tasks_closed" }, manager), await trial({ "forum.trial.end": "manager" }, manager)];
	blockedThenProceeds(all, mgr, "trial.end", "refuse", "trial.end");
	assert.match(keyed(all, "trial.end", "refuse")[0]!.reason, /K1/);
	assert.equal(mgr.summary.end_reason, "manager_done");
});

test("rules behaviour: role.tools", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	// Q-M4-19: `role.tools: enforce` refuses an edit by a `no_edit` member (the reviewer card)
	const manager = managerScript({ plan: plan([planTask("m1")], [{ name: "m1", role_card: "reviewer" }]) });
	const members = { m1: memberScript(() => [{ tool: "write", input: { path: "r.txt", content: "review\n" } }]) };
	const [enforce, ignore] = [await trial({ "forum.role.tools": "enforce" }, manager, members), await trial({ "forum.role.tools": "ignore" }, manager, members)];
	blockedThenProceeds(enforce, ignore, "role.tools", "refuse", "tool.call");
	assert.ok(!existsSync(join(enforce.repo, "r.txt")) && existsSync(join(ignore.repo, "r.txt")));
	assert.equal(enforce.eventsOf("member_spawned")[0]!.role_card, "reviewer");
});

// ---------------------------------------------------------------- thread-scoped rules (BR-14 to BR-19)

const twoWorkThreads = plan([planTask("m1"), planTask("m2")], ["m1", "m2"], [workThread("K1"), workThread("K2")]);

test("rules behaviour: thread.join", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: twoWorkThreads });
	const members = { m1: memberScript(() => [{ tool: "join_thread", input: { thread: "T3" } }]), m2: memberScript() };
	const [assigned, open] = [await trial({ "thread_types.work.thread.join": "assigned" }, manager, members), await trial({ "thread_types.work.thread.join": "open" }, manager, members)];
	blockedThenProceeds(assigned, open, "thread.join", "refuse", "thread.join");
	assert.ok(open.eventsOf("thread_joined").some((e) => e.thread === "T3" && e.member === "m1" && e.cause === "self"));
});

test("rules behaviour: thread.join (request)", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const members = { m1: memberScript(() => [{ tool: "join_thread", input: { thread: "T3" } }]), m2: memberScript() };
	const t = await trial({ "thread_types.work.thread.join": "request" }, managerScript({ plan: twoWorkThreads }), members);
	assert.ok(keyed(t, "thread.join", "defer", "thread.join").length >= 1);
	assert.ok(t.eventsOf("thread_joined").some((e) => e.thread === "T3" && e.member === "m1"), "joined once approved");
});

test("rules behaviour: thread.read", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: twoWorkThreads });
	const members = { m1: memberScript(() => [{ tool: "read_thread", input: { thread: "T3" } }]), m2: memberScript() };
	const [part, all] = [await trial({ "forum.thread.read": "participants" }, manager, members), await trial({ "forum.thread.read": "all" }, manager, members)];
	blockedThenProceeds(part, all, "thread.read", "refuse", "thread.read");
});

test("rules behaviour: thread.post", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: twoWorkThreads });
	const members = { m1: memberScript(() => [{ tool: "post", input: { thread: "T3", text: "A word from m1." } }]), m2: memberScript() };
	const [part, all] = [await trial({ "forum.thread.post": "participants" }, manager, members), await trial({ "forum.thread.post": "all" }, manager, members)];
	blockedThenProceeds(part, all, "thread.post", "refuse", "thread.post");
	const postedInT3 = (t: ScriptedTrial) => t.eventsOf("post").filter((e) => (e.post as { thread?: string; author?: string }).author === "m1").length;
	assert.equal(postedInT3(part), 0);
	assert.equal(postedInT3(all), 1);
});

test("rules behaviour: thread.notify", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1"), planTask("m2")], ["m1", "m2"]) });
	const members = { m1: memberScript(() => [{ tool: "post", input: { thread: "T1", text: "News for nobody in particular." } }]), m2: memberScript() };
	const [mentions, all] = [await trial({ "thread_types.general.thread.notify": "mentions" }, manager, members), await trial({ "thread_types.general.thread.notify": "all" }, manager, members)];
	blockedThenProceeds(mentions, all, "thread.notify", "route", "message.route");
	assert.deepEqual(keyed(mentions, "thread.notify", "route")[0]!.deliver, []);
});

test("rules behaviour: thread.tools", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1")], ["m1"], [workThread("K1")]) });
	const members = { m1: memberScript(() => [{ tool: "write", input: { path: "w.txt", content: "work\n" } }]) };
	const [noEdit, inherit] = [await trial({ "thread_types.work.thread.tools": "no_edit" }, manager, members), await trial({ "thread_types.work.thread.tools": "inherit" }, manager, members)];
	blockedThenProceeds(noEdit, inherit, "thread.tools", "refuse", "tool.call");
	assert.ok(!existsSync(join(noEdit.repo, "w.txt")) && existsSync(join(inherit.repo, "w.txt")));
});

test("rules behaviour: thread.max_members", { timeout: TRIAL_TIMEOUT_MS }, async () => {
	const manager = managerScript({ plan: plan([planTask("m1"), planTask("m2")], ["m1", "m2"], [workThread("K1")]) });
	const members = { m1: memberScript(), m2: memberScript(() => [{ tool: "join_thread", input: { thread: "T2" } }]) };
	const open = { "thread_types.work.thread.join": "open" };
	const [one, none] = [await trial({ ...open, "thread_types.work.thread.max_members": 1 }, manager, members), await trial({ ...open, "thread_types.work.thread.max_members": null }, manager, members)];
	blockedThenProceeds(one, none, "thread.max_members", "refuse", "thread.join");
	assert.ok(none.eventsOf("thread_joined").some((e) => e.thread === "T2" && e.member === "m2"));
});

// ---------------------------------------------------------------- Q-M4-21: rule failure end to end

for (const [value, code] of [["throw", "threw"], ["loop", "timeout"]] as const) {
	test(`rule failure: a rule that misbehaves only under a non-default value (${value}) makes the trial rule_invalid; comparison modes are unaffected`, { timeout: TRIAL_TIMEOUT_MS }, async () => {
		const dir = versionWithFixtures({ "fx.tool_call": "allow" });
		const manager = managerScript({ before: [call("ls", { path: "." })] });
		const ok = await runScriptedTrial({ versionDir: dir, set: { "forum.team.min": 0 }, manager, wallClockSec: 90 });
		assert.deepEqual([ok.summary.valid, ok.summary.validity, ok.ruleErrors().length], [true, "valid", 0], "the default is harmless");
		const bad = await runScriptedTrial({ versionDir: dir, set: { "forum.team.min": 0, "forum.fx.tool_call": value }, manager, wallClockSec: 90 });
		assert.ok(["manager_done", "manager_wake_limit"].includes(bad.summary.end_reason), `the trial completes: ${bad.summary.end_reason}`);
		assert.ok(bad.ruleErrors().some((e) => e.rule === "fx.tool_call" && e.hook === "tool.call" && e.code === code));
		assert.deepEqual([bad.summary.valid, bad.summary.validity], [false, "rule_invalid"]);
		// single mode against the same version loads no rule file (K-6)
		const single = await runTrial({ single: ({ step }) => (step === 0 ? hcall("ls", { path: "." }) : hsay("Done.")) }, { mode: "single", extra: { versionDir: dir } });
		assert.equal((single.summary as { validity?: string }).validity, "valid");
		assert.ok(!single.runtime.hooks || single.runtime.hooks.rules.length === 0, "no rule is loaded in single mode");
	});
}
