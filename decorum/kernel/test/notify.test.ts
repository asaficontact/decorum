// Notification caps and quiescence (M4 stream B, W4.7; Q-M4-5, the liveness wake of Q-M4-17): F-23 per (rule,
// recipient) minimum gap and maximum per trial in trial time, dropped notifications logged and counted, F-24 an
// undelivered notification replaced (not counted as dropped), F-24a tool.result/usage.update notifications queued
// and never waking, F-24b text_chars, F-13 truncation; the quiescence wake of the manager (N-4), once per episode.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { MANAGER, NOTIFY_MAX_PER_TRIAL, NOTIFY_MIN_GAP_SEC, RULE_TEXT_MAX_CHARS } from "../src/constants.ts";
import { checkQuiescence, inboxOf, setWaker, takeInbox, waitFor } from "../src/delivery.ts";
import { actorOf, ruleTextChars } from "../src/hooks.ts";
import { type Fake, fakeRuntime, rule, team , takeFakes, traceProblems } from "./bus-fixtures.ts";

// Every fake trial's trace validates against trace.schema.json and folds to the counters (TR-5, stream D's foldDiffs).
afterEach(() => {
	for (const f of takeFakes()) assert.deepEqual(traceProblems(f), []);
});

const tool = (f: Fake, who = "m1") => f.bus.raise("tool.call", { actor: actorOf(who), thread: null, task: null, tool: "read", input: {}, paths: [], mutating: false }, { agent: who, tool: "read" });
const usage = (f: Fake, who = "m1") => f.bus.raise("usage.update", { actor: actorOf(who), thread: null, task: null, delta_usd: 0.01 }, { agent: who, tool: "usage" });
const result = (f: Fake, who = "m1") =>
	f.bus.raise("tool.result", { actor: actorOf(who), thread: null, task: null, tool: "read", input: {}, paths: [], paths_exact: true, is_error: false, output_head: "" }, { agent: who, tool: "read" });

function setup() {
	const n = rule("n.tell", `{ "tool.call": (e, s) => notify([s.manager, "m2"], "call " + s.clock.elapsed_sec), "tool.result": (e, s) => notify(s.manager, "result " + s.clock.elapsed_sec), "usage.update": (e, s) => notify(s.manager, "spent") }`);
	const o = rule("o.other", `{ "tool.call": (e, s) => notify(s.manager, "other") }`);
	const f = fakeRuntime([n, o], { "n.tell": "on", "o.other": "on" });
	team(f, ["m1", "working"], ["m2", "idle"]);
	const woken: string[] = [];
	for (const name of [MANAGER, "m1", "m2"]) setWaker(f.rt, name, () => woken.push(name));
	return { f, woken };
}

test("F-23: per (rule, recipient) at most one notification per NOTIFY_MIN_GAP_SEC of trial time; a drop is logged dropped:true and counted; other rules are not capped", async () => {
	const { f, woken } = setup();
	tool(f);
	assert.deepEqual(woken, [MANAGER, "m2", MANAGER], "both rules delivered (and woke)");
	tool(f);
	const notes = f.trace.of("notification");
	assert.deepEqual(notes.map((e) => [e.rule, e.dropped, e.recipients]), [
		["n.tell", false, [MANAGER, "m2"]],
		["o.other", false, [MANAGER]],
		["n.tell", true, [MANAGER, "m2"]],
		["o.other", true, [MANAGER]],
	]);
	assert.equal(f.stats.notifications_dropped, 2);
	assert.equal(f.stats.rules["n.tell"]!.by_hook["tool.call"]!.notify, 2, "dropped ones are counted in notify");
	assert.equal(woken.length, 3, "a dropped notification reaches nobody");
	await f.scheduler.advance(NOTIFY_MIN_GAP_SEC * 1000);
	tool(f);
	assert.deepEqual(f.trace.of("notification").slice(4).map((e) => e.dropped), [false, false]);
	// F-24b: every rule-authored string logged with its length; chars per rule fold the events
	const chars = f.trace.of("notification").filter((e) => e.rule === "n.tell").reduce((s, e) => s + e.text_chars, 0);
	assert.equal(f.stats.rules["n.tell"]!.chars, chars);
	assert.ok(f.trace.of("notification").every((e) => e.text_chars === e.text.length && e.reason === e.text && e.hook === "tool.call" && e.member === "m1"));
	assert.equal(ruleTextChars(f.rt, "m2"), "call 0".length * 2 + "call 60".length, "every notification event listing it, dropped ones included (the fold of forum.jsonl)");
});

test("F-23: at most NOTIFY_MAX_PER_TRIAL per (rule, recipient) per trial", async () => {
	const { f } = setup();
	for (let i = 0; i < NOTIFY_MAX_PER_TRIAL + 3; i++) {
		tool(f);
		await f.scheduler.advance(NOTIFY_MIN_GAP_SEC * 1000);
	}
	const mine = f.trace.of("notification").filter((e) => e.rule === "n.tell");
	assert.equal(mine.filter((e) => !e.dropped).length, NOTIFY_MAX_PER_TRIAL);
	assert.equal(mine.filter((e) => e.dropped).length, 3);
});

test("F-24a: notifications from tool.result and usage.update are queued (queued:true) and never wake; a rule notifying on every usage.update causes no wake", async () => {
	const { f, woken } = setup();
	for (let i = 0; i < 5; i++) {
		usage(f);
		await f.scheduler.advance(NOTIFY_MIN_GAP_SEC * 1000);
	}
	assert.deepEqual(woken, [], "no wake, so no additional model call");
	assert.ok(f.trace.of("notification").every((e) => e.queued && !e.dropped));
	assert.equal(f.trace.of("notification").length, 5);
	// F-24: each one replaced the undelivered one from the same rule
	assert.deepEqual(inboxOf(f.rt, MANAGER).map((i) => i.line), ["[rule n.tell] spent"]);
	assert.equal(f.stats.notifications_dropped, 0, "a replaced notification is not dropped");
});

test("F-24: an undelivered notification from the same rule is replaced, not added; it does not wake twice", async () => {
	const { f, woken } = setup();
	result(f);
	await f.scheduler.advance(NOTIFY_MIN_GAP_SEC * 1000);
	result(f);
	assert.deepEqual(inboxOf(f.rt, MANAGER).map((i) => i.line), ["[rule n.tell] result 60"]);
	assert.deepEqual(woken, []);
	takeInbox(f.rt, MANAGER);
	await f.scheduler.advance(NOTIFY_MIN_GAP_SEC * 1000);
	result(f);
	assert.deepEqual(inboxOf(f.rt, MANAGER).map((i) => i.line), ["[rule n.tell] result 120"], "after the inbox was read, a new one is added");
});

test("F-13: a notification text over RULE_TEXT_MAX_CHARS is truncated; text_chars is the logged length", () => {
	const r = rule("l.long", `{ "tool.call": (e, s) => notify(s.manager, "y".repeat(700)) }`);
	const f = fakeRuntime([r], { "l.long": "on" });
	team(f, ["m1", "working"]);
	tool(f);
	const [n] = f.trace.of("notification");
	assert.equal(n!.text.length, RULE_TEXT_MAX_CHARS);
	assert.equal(n!.text_chars, RULE_TEXT_MAX_CHARS);
});

test("N-4 quiescence: when every live member waits and no agent works, the manager's wait returns at once, `quiescent` is logged once per episode", async () => {
	const f = fakeRuntime([]);
	team(f, ["m1", "working"], ["m2", "working"], ["m3", "idle"]);
	f.members.get("m1")!.current_task = "K1";
	f.members.get("m2")!.current_task = "K2";
	f.agents.get(MANAGER)!.running = true;
	const mgr = waitFor(f.rt, MANAGER, 600, undefined);
	const w1 = waitFor(f.rt, "m1", 600, undefined);
	assert.deepEqual(f.trace.of("quiescent"), [], "m2 is still working");
	const w2 = waitFor(f.rt, "m2", 600, undefined);
	assert.deepEqual(f.trace.of("quiescent").map((e) => e.waiting), [["m1", "m2"]]);
	assert.match(await mgr, /^\[forum\] New message:\nEvery live member is waiting and no agent is working \(waiting: m1, m2\)\.\n\nMembers: /);
	assert.equal(checkQuiescence(f.rt), false, "the manager is mid-turn again");
	const again = waitFor(f.rt, MANAGER, 30, undefined);
	assert.equal(f.trace.of("quiescent").length, 1, "once per episode: nothing changed");
	await f.scheduler.advance(30_000);
	assert.match(await again, /^No forum message in 30 s\./);
	// a member works, then waits again: a new episode
	takeInbox(f.rt, "m1");
	f.members.get("m1")!.state = "working";
	checkQuiescence(f.rt);
	f.members.get("m1")!.state = "waiting";
	f.agents.get(MANAGER)!.running = false;
	const woken: string[] = [];
	setWaker(f.rt, MANAGER, () => woken.push(MANAGER));
	assert.equal(checkQuiescence(f.rt), true);
	assert.deepEqual(woken, [MANAGER], "an idle manager is woken through its loop's waker");
	f.rt.abort.abort();
	await Promise.all([w1, w2]);
});

test("the manager's wait returns at once when no member has a task in progress", async () => {
	const f = fakeRuntime([]);
	team(f, ["m1", "idle"]);
	assert.match(await waitFor(f.rt, MANAGER, 600, undefined), /^No member has a task in progress/);
});
