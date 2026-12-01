// The hook bus (M4 stream B: W4.5..W4.8, bus part of W4.13; Q-M4-2, Q-M4-6 bus part, TR-5 counts of Q-M4-20):
// every hook raisable, R-6 thread resolution and scope (R-5..R-8b), resolution and the decision event (F-7, F-8,
// TR-4a), per-handler counts (TR-5), probes and their promotion, describe_only (K-7a), rule_error events, observers,
// the evaluate/record split of trial.end. Driven through a fake forum runtime (test/bus-fixtures.ts) and the real
// forumHookHost, with rules written inline or taken from versions/v000-base.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, test } from "node:test";
import type { HookName } from "../src/api.ts";
import { HOOKS } from "../src/api.ts";
import { MANAGER, RULE_TEXT_MAX_CHARS } from "../src/constants.ts";
import type { HookObservation } from "../src/hooks.ts";
import { actorOf, KERNEL_ACTOR, ruleTextChars, threadRef } from "../src/hooks.ts";
import { baseRule, fakeRuntime, member, rule, team , takeFakes, traceProblems } from "./bus-fixtures.ts";

// Every fake trial's trace validates against trace.schema.json and folds to the counters (TR-5, stream D's foldDiffs).
afterEach(() => {
	for (const f of takeFakes()) assert.deepEqual(traceProblems(f), []);
});

/** SHA-256 of decorum/kernel/src/api.ts at the tag phase1-contracts (MC). api.ts is frozen. */
const API_TS_AT_PHASE1_CONTRACTS = "aa6e68670d47a780c7ffab556da7e6f96de4b208f91ae71d5e873730a5afaf02";

test("Q-M3-7: api.ts is still the file tagged phase1-contracts (pinned hash; and the tag's bytes when the tag is in this clone)", () => {
	const file = join(import.meta.dirname, "..", "src", "api.ts");
	const bytes = readFileSync(file);
	assert.equal(createHash("sha256").update(bytes).digest("hex"), API_TS_AT_PHASE1_CONTRACTS);
	const tagged = spawnSync("git", ["show", "phase1-contracts:decorum/kernel/src/api.ts"], { cwd: import.meta.dirname, maxBuffer: 16 * 1024 * 1024 });
	if (tagged.status === 0) assert.ok(tagged.stdout.equals(bytes), "api.ts equals the tagged file byte for byte");
});

const toolCall = (name: string, tool = "write") => ({ actor: actorOf(name), thread: null, task: null, tool, input: { path: "a.py" }, paths: ["a.py"], mutating: tool === "write" || tool === "edit" });

/** Minimal fields for each hook (the bus fills hook, seq, at, approved). */
function fieldsFor(hook: HookName): Record<string, unknown> {
	const base = { actor: actorOf("m1"), thread: null, task: null };
	switch (hook) {
		case "trial.start":
			return { ...base, actor: KERNEL_ACTOR };
		case "trial.end":
			return { ...base, actor: actorOf(MANAGER), open_tasks: [] };
		case "plan.submit":
			return { ...base, actor: actorOf(MANAGER), plan: { tasks: [], team: [], threads: [] } };
		case "plan.amend":
			return { ...base, change: { kind: "cancel_task", task: "K1", reason: "r" } };
		case "task.assign":
			return { ...base, assignee: "m1", previous_owner: null, claim: true };
		case "task.start":
			return { ...base, actor: KERNEL_ACTOR, member: "m1", open_dependencies: [] };
		case "task.close":
			return { ...base, summary: "s", evidence: null, owner: "m1" };
		case "member.spawn":
			return { ...base, actor: KERNEL_ACTOR, members: [{ name: "m1", role_card: null, persona: null }], count: 1, cause: "task" };
		case "member.resume":
			return { ...base, actor: KERNEL_ACTOR, member: "m1", cause: "post" };
		case "member.idle":
			return { ...base, member: "m1", consecutive: 1, last_text: "" };
		case "thread.create":
			return { ...base, type: "work", title: "t", goal: "g", tasks: [] };
		case "thread.join":
			return { ...base, thread: threadRef("T1", "general"), member: "m1", cause: "self" };
		case "thread.read":
		case "thread.close":
			return { ...base, thread: threadRef("T1", "general"), summary: "s" };
		case "thread.post":
			return { ...base, thread: threadRef("T1", "general"), text: "hi", mentions: [], kind: "note" };
		case "message.route":
			return { ...base, message: { kind: "post", seq: 1, thread: "T1", post: { id: "P1", author: "m1", at: "", kind: "note", mentions: [], chars: 2 } }, routing: { deliver: [], queue: [] } };
		case "tool.call":
			return toolCall("m1", "read");
		case "tool.result":
			return { ...base, tool: "read", input: {}, paths: [], paths_exact: true, is_error: false, output_head: "" };
		case "usage.update":
			return { ...base, delta_usd: 0.01 };
		case "clock.tick":
			return { ...base, actor: KERNEL_ACTOR, elapsed_sec: 30 };
	}
}

test("W4.13: all 20 hooks are raisable and reach a handler for each; a name that is not a hook throws", () => {
	const on = `{ ${HOOKS.map((h) => `${JSON.stringify(h)}: () => undefined`).join(", ")} }`;
	const f = fakeRuntime([rule("fx.every", on)], { "fx.every": "on" });
	team(f, ["m1", "working"]);
	const seen: string[] = [];
	f.bus.observe((o) => seen.push(o.hook));
	for (const hook of HOOKS) f.bus.raise(hook, fieldsFor(hook) as never, { agent: "m1", tool: "t" });
	assert.deepEqual(seen, [...HOOKS]);
	assert.deepEqual([...f.bus.raised].sort(), [...HOOKS].sort());
	assert.throws(() => f.bus.evaluate("no.such" as never, {} as never), /not a hook/);
});

test("F-7/F-8, TR-4a, TR-5: two refusals give one decision event with also_refused; a losing defer is in also_deferred; every handler return is counted", () => {
	const a = rule("a.first", `{ "task.close": () => refuse("A says no") }`);
	const b = rule("b.second", `{ "task.close": () => refuse("B says no") }`);
	const c = rule("c.third", `{ "task.close": (e, s) => defer(s.manager, "ok?") }`);
	const d = rule("d.fourth", `{ "task.close": () => undefined }`);
	const f = fakeRuntime([d, c, b, a], { "a.first": "on", "b.second": "on", "c.third": "on", "d.fourth": "on" });
	team(f, ["m1", "working"]);
	f.forum.add({ id: "T2", type: "work", participants: [MANAGER, "m1"] });
	f.plan.add({ id: "K1", owner: "m1", thread: "T2", state: "in_progress" });
	const o = f.bus.raise("task.close", { actor: actorOf("m1"), thread: threadRef("T2", "work"), task: "K1", summary: "s", evidence: null, owner: "m1" }, { agent: "m1", tool: "close_task", toolCallId: "call_1" });
	assert.equal(o.effect, "refuse");
	assert.equal(o.rule, "a.first");
	const decisions = f.trace.of("decision");
	assert.equal(decisions.length, 1);
	assert.deepEqual(
		{ ...decisions[0], seq: 0, at: "" },
		{
			seq: 0,
			at: "",
			kind: "decision",
			actor: { name: "m1", role: "member" },
			task: "K1",
			thread: "T2",
			thread_type: "work",
			rule: "a.first",
			value: "on",
			hook: "task.close",
			effect: "refuse",
			member: "m1",
			reason: "A says no",
			text_chars: 9,
			tool: "close_task",
			tool_call_id: "call_1",
			request: null,
			also_refused: ["b.second"],
			also_deferred: ["c.third"],
		},
	);
	const counts = (k: string) => f.stats.rules[k]!.by_hook["task.close"];
	assert.deepEqual(counts("a.first"), { evaluations: 1, allow: 0, refuse: 1, defer: 0, notify: 0, route: 0, errors: 0 });
	assert.deepEqual(counts("b.second"), { evaluations: 1, allow: 0, refuse: 1, defer: 0, notify: 0, route: 0, errors: 0 });
	assert.deepEqual(counts("c.third"), { evaluations: 1, allow: 0, refuse: 0, defer: 1, notify: 0, route: 0, errors: 0 });
	assert.deepEqual(counts("d.fourth"), { evaluations: 1, allow: 1, refuse: 0, defer: 0, notify: 0, route: 0, errors: 0 });
	assert.equal(f.stats.rules["a.first"]!.chars, 9, "chars: the rule's own decision text");
	assert.equal(f.stats.rules["b.second"]!.chars, 0, "an also_refused rule shows chars 0");
	// The fold of the trace (TR-5): one decision counted for its rule and each also_* rule.
	const fold: Record<string, { refuse: number; defer: number }> = {};
	for (const ev of decisions) {
		const add = (k: string, e: "refuse" | "defer") => ((fold[k] ??= { refuse: 0, defer: 0 })[e] += 1);
		add(ev.rule, ev.effect);
		for (const k of ev.also_refused) add(k, "refuse");
		for (const k of ev.also_deferred) add(k, "defer");
	}
	for (const [k, v] of Object.entries(fold)) assert.deepEqual({ refuse: counts(k)!.refuse, defer: counts(k)!.defer }, v, k);
	// S-9 and S-10c: one decision entry, an effect record per rule.
	assert.deepEqual(f.bus.decisions.map((x) => [x.rule, x.effect, x.seq]), [["a.first", "refuse", decisions[0]!.seq]]);
	assert.deepEqual(f.bus.effects.get("b.second")!.map((x) => x.effect), ["refuse"]);
	assert.deepEqual(f.bus.effects.get("c.third")!.map((x) => x.effect), ["defer"]);
	assert.equal(ruleTextChars(f.rt, "m1"), 9, "a decision on m1's action reached m1");
	assert.equal(f.members.get("m1")!.rule_text_chars, 9);
});

test("TR-5: a notify-only handler counts allow and notify; a throwing handler counts evaluations, errors and allow; stats exist for every handled hook", () => {
	const n = rule("n.notes", `{ "tool.call": (e, s) => notify(s.manager, "saw " + e.tool), "member.resume": () => undefined }`);
	const t = rule("t.throws", `{ "tool.call": () => { throw new Error("boom"); } }`);
	const f = fakeRuntime([n, t], { "n.notes": "on", "t.throws": "on" });
	team(f, ["m1", "working"]);
	f.bus.raise("tool.call", toolCall("m1", "read"), { agent: "m1", tool: "read" });
	assert.deepEqual(f.stats.rules["n.notes"]!.by_hook["tool.call"], { evaluations: 1, allow: 1, refuse: 0, defer: 0, notify: 1, route: 0, errors: 0 });
	assert.deepEqual(f.stats.rules["n.notes"]!.by_hook["member.resume"], { evaluations: 0, allow: 0, refuse: 0, defer: 0, notify: 0, route: 0, errors: 0 });
	assert.deepEqual(f.stats.rules["t.throws"]!.by_hook["tool.call"], { evaluations: 1, allow: 1, refuse: 0, defer: 0, notify: 0, route: 0, errors: 1 });
	assert.equal(f.stats.rule_errors, 1);
	assert.equal(f.stats.rules["t.throws"]!.errors, 1);
	const [err] = f.trace.of("rule_error");
	assert.deepEqual({ ...err, seq: 0, at: "" }, {
		seq: 0,
		at: "",
		kind: "rule_error",
		actor: { name: "m1", role: "member" },
		task: null,
		thread: null,
		thread_type: null,
		member: "m1",
		rule: "t.throws",
		hook: "tool.call",
		code: "threw",
		message: "Error: boom",
	});
	assert.match(f.logLines.join("\n"), /rule_error t\.throws tool\.call threw \(actor m1\): Error: boom/);
	assert.equal(f.trace.of("notification").length, 1);
	assert.equal(f.stats.rules["n.notes"]!.chars, "saw read".length);
});

test("F-13a: a probe counts only probe_evaluations, logs no decision and drops notifications; promote makes it a recorded raise", () => {
	const r = rule("r.refuser", `{ "task.assign": (e, s) => [refuse("not " + e.assignee), notify(s.manager, "probed")] }`);
	const f = fakeRuntime([r], { "r.refuser": "on" });
	team(f, ["m1", "working"]);
	const fields = { actor: actorOf(MANAGER), thread: null, task: "K1", assignee: "m1", previous_owner: null, claim: false };
	const p = f.bus.probe("task.assign", fields);
	assert.equal(p.effect, "refuse");
	assert.deepEqual(p.notifications, []);
	assert.equal(f.stats.rules["r.refuser"]!.probe_evaluations, 1);
	assert.equal(f.stats.rules["r.refuser"]!.by_hook["task.assign"], undefined, "a probe adds no per-hook counts");
	assert.deepEqual(f.trace.kinds(), []);
	const o = f.bus.promote(p, { agent: MANAGER, tool: "submit_plan" });
	assert.equal(o.effect, "refuse");
	assert.equal(f.stats.rules["r.refuser"]!.probe_evaluations, 0);
	assert.deepEqual(f.stats.rules["r.refuser"]!.by_hook["task.assign"], { evaluations: 1, allow: 0, refuse: 1, defer: 0, notify: 1, route: 0, errors: 0 });
	assert.deepEqual(f.trace.kinds(), ["decision", "notification"]);
	assert.throws(() => f.bus.promote(o, { agent: MANAGER, tool: "x" }), /twice/);
	assert.throws(() => f.bus.promote(f.bus.evaluate("task.assign", fields), { agent: MANAGER, tool: "x" }), /probe/);
});

test("observers see every handler call, probes included, with the effects returned (accepted or not)", () => {
	const r = rule("o.rule", `{ "tool.call": (e) => e.tool === "bash" ? route({ deliver: [], queue: [] }) : undefined }`);
	const f = fakeRuntime([r], { "o.rule": "on" });
	team(f, ["m1", "working"]);
	const seen: HookObservation[] = [];
	const stop = f.bus.observe((o) => seen.push(o));
	f.bus.raise("tool.call", toolCall("m1", "read"), { agent: "m1", tool: "read" });
	f.bus.probe("tool.call", toolCall("m1", "bash"));
	stop();
	f.bus.raise("tool.call", toolCall("m1", "read"), { agent: "m1", tool: "read" });
	assert.deepEqual(seen.map((o) => [o.hook, o.probe, o.rule, o.value, o.effects, o.errors]), [
		["tool.call", false, "o.rule", "on", ["allow"], []],
		["tool.call", true, "o.rule", "on", ["route"], ["effect_not_accepted"]],
	]);
	assert.equal(seen[1]!.event.hook, "tool.call");
});

test("K-7a: a describe_only rule is not called and produces no count or event; per rule, the other refusing rule still refuses", () => {
	const a = rule("a.refuse", `{ "tool.call": () => refuse("A") }`);
	const b = rule("b.refuse", `{ "tool.call": () => refuse("B") }`);
	const f = fakeRuntime([a, b], { "a.refuse": "on", "b.refuse": "on" });
	team(f, ["m1", "working"]);
	const seen: string[] = [];
	f.bus.observe((o) => seen.push(o.rule));
	f.setRuleModes({ rule_mode: "per_rule", rule_modes: { "a.refuse": "describe_only" } });
	const o = f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" });
	assert.equal(o.rule, "b.refuse");
	assert.deepEqual(o.alsoRefused, []);
	assert.deepEqual(seen, ["b.refuse"], "the describe_only rule's handler is never called");
	assert.equal(f.stats.rules["a.refuse"]!.by_hook["tool.call"]!.evaluations, 0);
	f.setRuleModes({ rule_mode: "describe_only", rule_modes: { "a.refuse": "describe_only", "b.refuse": "describe_only" } });
	assert.equal(f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" }).effect, "allow", "under all=describe_only every action is allowed");
	assert.deepEqual(seen, ["b.refuse"]);
	assert.equal(f.trace.of("decision").length, 1);
});

test("Q-M4-2 R-6: a thread-less hook uses the actor's current task's thread (and its type's value); the manager's tool call uses the forum value", () => {
	const r = rule("s.scope", `{ "tool.call": (e, s, v) => refuse("value " + v + " thread " + (e.thread ? e.thread.id + "/" + e.thread.type : "none") + " task " + e.task) }`, {
		scope: ["forum", "thread_type"],
		values: ["forum_v", "work_v"],
	});
	const f = fakeRuntime([r], { "s.scope": "forum_v" }, { work: { "s.scope": "work_v" } });
	team(f, ["m1", "working"], ["m2", "idle"]);
	f.forum.add({ id: "T2", type: "work", participants: [MANAGER, "m1"] });
	f.plan.add({ id: "K1", owner: "m1", thread: "T2", state: "in_progress" });
	assert.equal(f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" }).reason, "value work_v thread T2/work task K1");
	assert.equal(f.bus.raise("tool.call", toolCall("m2"), { agent: "m2", tool: "write" }).reason, "value forum_v thread none task null", "no current task");
	assert.equal(f.bus.raise("tool.call", toolCall(MANAGER), { agent: MANAGER, tool: "write" }).reason, "value forum_v thread none task null", "the manager");
	// a kernel-actor member hook resolves from the member the event is about
	const idle = rule("s.idle", `{ "member.resume": (e, s, v) => refuse(v + " " + (e.thread ? e.thread.id : "none")) }`, { scope: ["forum", "thread_type"], values: ["forum_v", "work_v"] });
	const g = fakeRuntime([idle], { "s.idle": "forum_v" }, { work: { "s.idle": "work_v" } });
	team(g, ["m1", "idle"]);
	g.forum.add({ id: "T2", type: "work" });
	g.plan.add({ id: "K1", owner: "m1", thread: "T2", state: "close_pending" });
	assert.equal(g.bus.probe("member.resume", { actor: KERNEL_ACTOR, thread: null, task: null, member: "m1", cause: "post" }).reason, "work_v T2");
});

test("Q-M4-2 R-5/R-8a/R-18: thread.create resolves with the requested type; a thread-type-only rule is not called with no thread; no default fallback for a key the rulebook lacks", () => {
	const create = rule("s.create", `{ "thread.create": (e, s, v) => refuse(v) }`, { scope: ["forum", "thread_type"], values: ["forum_v", "work_v"] });
	const typeOnly = rule("s.typeonly", `{ "tool.call": () => refuse("type only") }`, { scope: ["thread_type"] });
	const missing = rule("s.missing", `{ "tool.call": () => refuse("missing") }`);
	const f = fakeRuntime([create, typeOnly, missing], { "s.create": "forum_v" }, { work: { "s.create": "work_v", "s.typeonly": "on" } });
	team(f, ["m1", "working"]);
	assert.equal(f.bus.raise("thread.create", { actor: actorOf("m1"), thread: null, task: null, type: "work", title: "t", goal: "g", tasks: [] }, { agent: "m1", tool: "open_thread" }).reason, "work_v");
	assert.equal(f.bus.raise("thread.create", { actor: actorOf("m1"), thread: null, task: null, type: "general", title: "t", goal: "g", tasks: [] }, { agent: "m1", tool: "open_thread" }).reason, "forum_v");
	assert.equal(f.trace.of("decision")[0]!.thread_type, "work", "a thread.create decision names the requested type");
	assert.equal(f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" }).effect, "allow", "s.typeonly has no thread; s.missing has no value");
	f.forum.add({ id: "T2", type: "work" });
	f.plan.add({ id: "K1", owner: "m1", thread: "T2", state: "in_progress" });
	assert.equal(f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" }).reason, "type only");
});

test("Q-M4-2: an object-valued key reaches the handler intact", () => {
	const spec = { kind: "object", fields: { limit: { kind: "int", min: 0, max: null }, mode: { kind: "enum", values: ["a", "b"] } } };
	const r = rule("s.object", `{ "tool.call": (e, s, v) => refuse(JSON.stringify(v)) }`, { spec, dflt: { limit: 1, mode: "a" } });
	const f = fakeRuntime([r], { "s.object": { limit: 7, mode: "b" } });
	team(f, ["m1", "working"]);
	const o = f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" });
	assert.deepEqual(JSON.parse(o.reason!), { limit: 7, mode: "b" });
	assert.deepEqual(f.trace.of("decision")[0]!.value, { limit: 7, mode: "b" });
});

test("F-13: a refusal reason over RULE_TEXT_MAX_CHARS is truncated; text_chars is its logged length", () => {
	const r = rule("l.long", `{ "tool.call": () => refuse("x".repeat(600)) }`);
	const f = fakeRuntime([r], { "l.long": "on" });
	team(f, ["m1", "working"]);
	const o = f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" });
	assert.equal(o.reason!.length, RULE_TEXT_MAX_CHARS);
	assert.equal(f.trace.of("decision")[0]!.text_chars, RULE_TEXT_MAX_CHARS);
});

test("F-11: an effect the hook does not accept is a rule_error, never converted; allow() is never discarded", () => {
	const r = rule("w.wrong", `{ "member.idle": () => [allow(), refuse("no")], "tool.call": () => route({ deliver: [], queue: [] }) }`);
	const f = fakeRuntime([r], { "w.wrong": "on" });
	team(f, ["m1", "working"]);
	assert.equal(f.bus.raise("member.idle", { actor: actorOf("m1"), thread: null, task: null, member: "m1", consecutive: 1, last_text: "" }, { agent: "m1", tool: "end_turn" }).effect, "allow");
	assert.equal(f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" }).effect, "allow");
	assert.deepEqual(f.trace.of("rule_error").map((e) => [e.hook, e.code]), [["member.idle", "effect_not_accepted"], ["tool.call", "effect_not_accepted"]]);
	assert.deepEqual(f.trace.of("decision"), []);
});

test("trial.end: evaluate changes nothing; record logs the end_turn decision; decision:false (the wake limit) logs only rule errors and counts nothing", () => {
	const r = rule("e.end", `{ "trial.end": () => refuse("not yet") }`);
	const f = fakeRuntime([r], { "e.end": "on" });
	team(f);
	const fields = { actor: actorOf(MANAGER), thread: null, task: null, open_tasks: ["K1"] };
	const d = f.bus.evaluate("trial.end", fields);
	assert.equal(d.effect, "refuse");
	assert.deepEqual(f.trace.kinds(), []);
	f.bus.record(d, { agent: MANAGER, tool: "end_turn" });
	assert.deepEqual(f.trace.of("decision").map((e) => [e.tool, e.member, e.reason]), [["end_turn", MANAGER, "not yet"]]);
	assert.throws(() => f.bus.record(d, { agent: MANAGER, tool: "end_turn" }), /twice/);
	const d2 = f.bus.evaluate("trial.end", fields);
	f.bus.record(d2, { agent: MANAGER, tool: "end_turn" }, { decision: false });
	assert.equal(f.trace.of("decision").length, 1);
	assert.equal(f.stats.rules["e.end"]!.by_hook["trial.end"]!.evaluations, 1);
});

test("the state view a rule reads: plan, members (unspawned included), threads with type and tasks, decisions with effect, effects, usage by task", () => {
	const r = rule("v.view", `{ "tool.call": (e, s) => refuse(JSON.stringify({
		plan: Object.keys(s.plan.tasks), members: Object.values(s.members).map((m) => m.name + ":" + m.state + ":" + m.current_task),
		thread: s.thread("T2") && [s.thread("T2").type, s.thread("T2").tasks, s.thread("T2").posts, s.posts("T2")[0].kind],
		decisions: s.decisions.map((d) => d.rule + ":" + d.effect), effects: s.effects("v.view").length,
		byTask: s.usage.by_task.K1 ? s.usage.by_task.K1.llm_calls : 0, requests: s.requests.length,
		card: s.member("m1").role_card }) ) }`);
	const f = fakeRuntime([r], { "v.view": "on" });
	team(f, ["m1", "working"], ["m2", "unspawned"]);
	f.members.get("m1")!.current_task = "K1";
	f.members.get("m1")!.role_card = "tester";
	f.forum.add({ id: "T2", type: "work", tasks: ["K1"], participants: [MANAGER, "m1"] });
	f.forum.postsBy.set("T2", [{ id: "P1", thread: "T2", author: "m1", text: "hello", mentions: [], at: "2026-12-02T10:00:01.000Z", kind: "question" }]);
	f.plan.add({ id: "K1", owner: "m1", thread: "T2", state: "in_progress", started_at: "2026-12-02T10:00:00.000Z" });
	f.bus.raise("usage.update", { actor: actorOf("m1"), thread: null, task: null, delta_usd: 0.25 }, { agent: "m1", tool: "usage" });
	const first = JSON.parse(f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" }).reason!);
	assert.deepEqual(first, {
		plan: ["K1"],
		members: ["m1:working:K1", "m2:unspawned:null"],
		thread: ["work", ["K1"], 1, "question"],
		decisions: [],
		effects: 0,
		byTask: 1,
		requests: 0,
		card: { name: "tester", tools: "inherit", thread_types: [] },
	});
	const second = JSON.parse(f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" }).reason!);
	assert.deepEqual([second.decisions, second.effects], [["v.view:refuse"], 1]);
	assert.deepEqual(f.bus.usageByTask.get("K1"), { usd: 0.25, llm_calls: 1 });
});

test("the state builder maps a MemberRecord (persona null -> empty string, tasks -> tasks_touched)", () => {
	const r = rule("m.view", `{ "tool.call": (e, s) => refuse(JSON.stringify(s.member("m3"))) }`);
	const f = fakeRuntime([r], { "m.view": "on" });
	team(f, ["m1", "working"]);
	f.members.set("m3", member("m3", "idle", { tasks: ["K1", "K2"], tasks_done: ["K1"], files_touched: ["a.py"], idle_turns: 2 }));
	const v = JSON.parse(f.bus.raise("tool.call", toolCall("m1"), { agent: "m1", tool: "write" }).reason!);
	assert.deepEqual(v, {
		name: "m3",
		role_card: null,
		persona: "",
		state: "idle",
		current_task: null,
		tasks_done: ["K1"],
		tasks_touched: ["K1", "K2"],
		files_touched: ["a.py"],
		spawned_at: "2026-12-02T10:00:00.000Z",
		last_active_at: null,
		idle_turns: 2,
	});
});

test("rule_error events always carry a hook from the enum and a key-pattern rule: an async error from a file path with no hook maps to the hook raised", () => {
	const hooksUrl = new URL("../src/hooks.ts", import.meta.url).href;
	const sandboxUrl = new URL("../src/sandbox.ts", import.meta.url).href;
	const script = `
		import { createContext, runInContext } from "node:vm";
		import { HookBus, actorOf } from ${JSON.stringify(hooksUrl)};
		import { trackRealm } from ${JSON.stringify(sandboxUrl)};
		const ctx = createContext({}, { microtaskMode: "afterEvaluate" });
		trackRealm(runInContext("Promise.prototype", ctx), { file: "/x/rules/fx.async.ts", key: null, lastHook: null });
		runInContext("Promise.reject(new Error('dropped'));", ctx);
		const events = [];
		const stats = { rules: {}, rule_errors: 0 };
		const host = { manager: "manager", now: () => 0, rulebook: () => ({ forum: {}, thread_types: {} }), ruleModes: () => ({ rule_mode: "enforce", rule_modes: {} }),
			stats: () => stats, stateData: () => ({}), currentTask: () => null, emit: (ev) => (events.push(ev), { ...ev, seq: events.length, at: "" }),
			log: () => {}, notify: () => null, requests: () => null, textChars: () => {} };
		setTimeout(() => {
			const bus = new HookBus([], host);
			bus.raise("tool.call", { actor: actorOf("m1"), thread: null, task: null, tool: "read", input: {}, paths: [], mutating: false }, { agent: "m1", tool: "read" });
			console.log(JSON.stringify([events.map((e) => [e.kind, e.rule, e.hook, e.code]), stats.rule_errors]));
		}, 50);
	`;
	const r = spawnSync(process.execPath, ["--max-old-space-size=256", "--input-type=module", "-e", script], { encoding: "utf8", timeout: 60_000 });
	assert.equal(r.status, 0, r.stderr);
	assert.deepEqual(JSON.parse(r.stdout.trim().split("\n").at(-1)!), [[["rule_error", "fx.async", "tool.call", "threw"]], 1]);
});

test("F-17 through the bus: a defer to a non-manager approver, or on the manager's own action, is a rule error and the action is allowed", () => {
	const r = rule("d.bad", `{ "task.close": (e) => defer(e.actor.name === "manager" ? "manager" : "m2", "?") }`);
	const f = fakeRuntime([r], { "d.bad": "on" });
	team(f, ["m1", "working"], ["m2", "working"]);
	const close = (who: string) => f.bus.raise("task.close", { actor: actorOf(who), thread: null, task: "K1", summary: "s", evidence: null, owner: "m1" }, { agent: who, tool: "close_task" });
	assert.equal(close("m1").effect, "allow");
	assert.equal(close(MANAGER).effect, "allow");
	assert.deepEqual(f.trace.of("rule_error").map((e) => e.code), ["effect_not_accepted", "effect_not_accepted"]);
	assert.equal(f.stats.rule_errors, 2, "the trial becomes rule_invalid (TR-5)");
	assert.deepEqual(f.trace.of("request_opened"), []);
});

test("v000-base thread.read refuses a non-participant under `participants` through the bus (a real rule file)", () => {
	const f = fakeRuntime([baseRule("thread.read")], { "thread.read": "participants" });
	team(f, ["m1", "working"], ["m2", "working"]);
	f.forum.add({ id: "T2", type: "work", participants: [MANAGER, "m1"] });
	const read = (who: string) => f.bus.raise("thread.read", { actor: actorOf(who), thread: threadRef("T2", "work"), task: null }, { agent: who, tool: "read_thread" }).effect;
	assert.equal(read("m1"), "allow");
	assert.equal(read("m2"), "refuse");
	assert.equal(read(MANAGER), "allow");
});
