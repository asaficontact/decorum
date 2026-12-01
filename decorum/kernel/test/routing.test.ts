// Routing and delivery (M4 stream B, W4.5; Q-M4-3, the list_threads filter of Q-M4-7, the held delivery of
// Q-M4-12): F-25 default routing, F-26 deliver vs queue, F-27 chained message.route rules (unknown agents dropped,
// deliver wins), F-28 requests and outcomes not routable, F-29 the read-permission notice, F-30 threadsForList.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import type { RoutedMessage } from "../src/api.ts";
import { MANAGER } from "../src/constants.ts";
import { deliverTo, inboxOf, queueTo, routeMessage, setWaker, takeInbox, threadsForList, waitFor } from "../src/delivery.ts";
import { actorOf, threadRef } from "../src/hooks.ts";
import type { Schema2Event } from "../src/trace.ts";
import { baseRule, type Fake, fakeRuntime, rule, team , takeFakes, traceProblems } from "./bus-fixtures.ts";

// Every fake trial's trace validates against trace.schema.json and folds to the counters (TR-5, stream D's foldDiffs).
afterEach(() => {
	for (const f of takeFakes()) assert.deepEqual(traceProblems(f), []);
});

/** Emits a post event in `thread` and routes it; returns the event. */
function post(f: Fake, thread: string, author: string, text: string): Schema2Event {
	const mentions = [...new Set([...text.matchAll(/@([a-z][a-z0-9-]*)/g)].map((m) => m[1]!))];
	const ev = f.trace.emit({ kind: "post", actor: actorOf(author), task: null, thread, thread_type: f.forum.thread(thread).type, post: { id: `P${f.trace.events.length + 1}`, thread, author, text, kind: "note", mentions, at: "" } });
	const msg: RoutedMessage = { kind: "post", seq: ev.seq, thread, post: { id: ev.post.id, author, at: "", kind: "note", mentions, chars: text.length } };
	routeMessage(f.rt, msg, ev);
	return ev;
}

/** A trial with the manager and m1 (working), m2 (idle), m3 (working) in T2 (work) and T1 (general), every waker recorded. */
function setup(rules = [] as Parameters<typeof fakeRuntime>[0], forum = {}, types = {}) {
	const f = fakeRuntime(rules, forum, types);
	team(f, ["m1", "working"], ["m2", "idle"], ["m3", "working"]);
	f.forum.add({ id: "T1", type: "general", participants: [MANAGER, "m1", "m2", "m3"] });
	f.forum.add({ id: "T2", type: "work", participants: [MANAGER, "m1", "m2", "m3"] });
	const woken: string[] = [];
	for (const n of [MANAGER, "m1", "m2", "m3", "m4"]) setWaker(f.rt, n, () => woken.push(n));
	return { f, woken };
}

const lines = (f: Fake, name: string) => inboxOf(f.rt, name).map((i) => i.line);

test("F-25: the default keeps an idle member asleep for a peer's post (queued) and wakes it for the manager's post or a mention", () => {
	const { f, woken } = setup();
	post(f, "T2", "m1", "progress");
	assert.deepEqual(woken, [MANAGER, "m3"]);
	assert.deepEqual(lines(f, "m2"), ["[T2] m1: progress"], "queued: in the inbox, not woken");
	assert.deepEqual(lines(f, "m1"), [], "not to the author");
	post(f, "T2", MANAGER, "everyone");
	assert.deepEqual(woken, [MANAGER, "m3", "m1", "m2", "m3"]);
	post(f, "T2", "m3", "@m2 look");
	assert.deepEqual(woken.slice(5), [MANAGER, "m1", "m2"]);
	assert.deepEqual(f.trace.of("routing"), [], "no routing event when no rule changed the default");
	assert.deepEqual(takeInbox(f.rt, "m2").map((i) => i.line), ["[T2] m1: progress", "[T2] manager: everyone", "[T2] m3: @m2 look"], "a queued message is read at the next wake");
});

test("BR-17 thread.notify: all keeps the default; mentions delivers to the mentioned only; digest queues the others; @all mentions everyone", () => {
	const types = (v: string) => ({ general: { "thread.notify": v }, work: { "thread.notify": v } });
	{
		const { f, woken } = setup([baseRule("thread.notify")], {}, types("all"));
		post(f, "T1", MANAGER, "hello");
		assert.deepEqual(woken, ["m1", "m2", "m3"]);
		assert.deepEqual(f.trace.of("routing"), []);
	}
	{
		const { f, woken } = setup([baseRule("thread.notify")], {}, types("mentions"));
		post(f, "T1", MANAGER, "@m1 [note]");
		assert.deepEqual(woken, ["m1"]);
		assert.deepEqual(lines(f, "m2"), []);
		const [r] = f.trace.of("routing");
		assert.deepEqual({ ...r, seq: 0, at: "" }, {
			seq: 0, at: "", kind: "routing", actor: { name: MANAGER, role: "manager" }, task: null, thread: "T1", thread_type: "general",
			rule: "thread.notify", value: "mentions", hook: "message.route", effect: "route", member: MANAGER, reason: null, message_seq: 1, deliver: ["m1"], queue: [],
		});
		assert.deepEqual(f.stats.rules["thread.notify"]!.by_hook["message.route"], { evaluations: 1, allow: 0, refuse: 0, defer: 0, notify: 0, route: 1, errors: 0 });
		post(f, "T1", "m1", "@all hi");
		assert.deepEqual(woken.slice(1), [MANAGER, "m2", "m3"]);
	}
	{
		const { f, woken } = setup([baseRule("thread.notify")], {}, types("digest"));
		post(f, "T1", MANAGER, "@m3 please");
		assert.deepEqual(woken, ["m3"]);
		assert.deepEqual([lines(f, "m1"), lines(f, "m2")], [["[T1] manager: @m3 please"], ["[T1] manager: @m3 please"]]);
	}
});

test("F-27: an agent in both lists is delivered; unknown agents are dropped; two route rules chain in key order", () => {
	const a = rule("a.route", `{ "message.route": () => route({ deliver: ["m2", "ghost"], queue: ["m2", "m3"] }) }`);
	const b = rule("b.route", `{ "message.route": (e) => route({ deliver: [...e.routing.deliver, "m1"], queue: e.routing.queue }) }`);
	const { f, woken } = setup([b, a], { "a.route": "on", "b.route": "on" });
	post(f, "T2", MANAGER, "x");
	assert.deepEqual(f.trace.of("routing").map((r) => [r.rule, r.deliver, r.queue]), [
		["a.route", ["m2"], ["m3"]],
		["b.route", ["m2", "m1"], ["m3"]],
	]);
	assert.deepEqual(woken, ["m2", "m1"]);
	assert.deepEqual(lines(f, "m3"), ["[T2] manager: x"]);
	assert.deepEqual(lines(f, "ghost"), []);
});

test("F-28: a rule that routes to nobody cannot hide a request or a decision outcome", () => {
	const hide = rule("a.hide", `{ "message.route": () => route({ deliver: [], queue: [] }) }`);
	const ask = rule("b.ask", `{ "task.close": (e, s) => e.approved ? undefined : defer(s.manager, "close?") }`);
	const { f, woken } = setup([hide, ask], { "a.hide": "on", "b.ask": "on" });
	post(f, "T2", "m1", "hidden");
	assert.deepEqual(woken, []);
	const o = f.bus.raise("task.close", { actor: actorOf("m1"), thread: threadRef("T2", "work"), task: "K1", summary: "s", evidence: null, owner: "m1" }, { agent: "m1", tool: "close_task" });
	assert.equal(o.request, "R1");
	assert.deepEqual(lines(f, MANAGER), ['[R1] m1 asks to close K1 (close?). Rule: b.ask. Answer with decide.']);
	f.requests.decide("R1", "reject", MANAGER, "not yet");
	assert.deepEqual(lines(f, "m1"), ["[R1] rejected: not yet"]);
	assert.deepEqual(woken, [MANAGER, "m1"]);
	assert.equal(f.stats.rules["a.hide"]!.by_hook["message.route"]!.evaluations, 1, "message.route was raised once: for the post only");
});

test("F-29: a mention to an agent without read permission delivers the notice without the text", () => {
	const { f, woken } = setup([baseRule("thread.read")], { "thread.read": "participants" });
	f.forum.add({ id: "T4", type: "work", participants: [MANAGER, "m1"] });
	post(f, "T4", "m1", "@m2 secret plan");
	assert.deepEqual(woken, [MANAGER, "m2"]);
	assert.deepEqual(lines(f, "m2"), ["You were mentioned in T4, which you may not read."]);
	const item = inboxOf(f.rt, "m2")[0]!;
	assert.equal(item.event.kind === "post" && item.event.post.text, "", "the item carries no post text");
	assert.equal(f.stats.rules["thread.read"]!.probe_evaluations, 1, "a probe, not a counted raise");
	// under `all` the mention delivers the post
	const g = setup([baseRule("thread.read")], { "thread.read": "all" });
	g.f.forum.add({ id: "T4", type: "work", participants: [MANAGER, "m1"] });
	post(g.f, "T4", "m1", "@m2 open plan");
	assert.deepEqual(lines(g.f, "m2"), ["[T4] m1: @m2 open plan"]);
});

test("F-30: threadsForList marks the threads the caller may not read", () => {
	const { f } = setup([baseRule("thread.read")], { "thread.read": "participants" });
	f.forum.add({ id: "T4", type: "work", participants: [MANAGER, "m1"] });
	assert.deepEqual(threadsForList(f.rt, "m2").map((t) => [t.thread.id, t.thread.type, t.thread.status, t.readable]), [
		["T1", "general", "open", true],
		["T2", "work", "open", true],
		["T4", "work", "open", false],
	]);
	assert.ok(threadsForList(f.rt, "m1").every((t) => t.readable));
});

test("F-25: task and thread messages: a close goes to the manager (not the thread owner), an assignment to the assignee and old owner, a stall to the manager, a reopen to owner, collaborators and dependents' owners, a thread close to every participant but the closer", () => {
	const { f, woken } = setup();
	f.plan.add({ id: "K1", owner: "m1", collaborators: ["m3"], thread: "T2", state: "in_progress" });
	f.plan.add({ id: "K2", owner: "m2", depends_on: ["K1"] });
	const route = (ev: Schema2Event, msg: RoutedMessage) => {
		woken.length = 0;
		routeMessage(f.rt, msg, ev);
		return [...woken];
	};
	const closed = f.trace.emit({ kind: "task_closed", actor: actorOf("m1"), task: "K1", thread: "T2", thread_type: "work", by: "m1", summary: "done", evidence: "ran it" });
	assert.deepEqual(route(closed, { kind: "task_closed", seq: closed.seq, task: "K1", thread: "T2", by: "m1" }), [MANAGER]);
	assert.deepEqual(lines(f, MANAGER), ["[K1] closed by m1: done\nEvidence: ran it"]);
	const assigned = f.trace.emit({ kind: "task_assigned", actor: actorOf(MANAGER), thread: "T2", thread_type: "work", task: "K1", assignee: "m3", previous_owner: "m1", claim: false });
	assert.deepEqual(route(assigned, { kind: "task_assigned", seq: assigned.seq, task: "K1", thread: "T2", by: MANAGER }), ["m3", "m1"]);
	assert.deepEqual(lines(f, "m3").at(-1), "[K1] assigned to you by manager");
	const stalled = f.trace.emit({ kind: "task_stalled", actor: { name: "kernel", role: "kernel" }, thread: "T2", thread_type: "work", task: "K1", member: "m1", last_text: "zzz" });
	assert.deepEqual(route(stalled, { kind: "task_stalled", seq: stalled.seq, task: "K1", thread: "T2", by: "kernel" }), [MANAGER]);
	const reopened = f.trace.emit({ kind: "task_reopened", actor: actorOf(MANAGER), thread: "T2", thread_type: "work", task: "K1", by: MANAGER, reason: "again" });
	assert.deepEqual(route(reopened, { kind: "task_reopened", seq: reopened.seq, task: "K1", thread: "T2", by: MANAGER }), ["m1", "m3", "m2"]);
	const tclosed = f.trace.emit({ kind: "thread_closed", actor: actorOf(MANAGER), thread: { id: "T2", type: "work", title: "t", owner: MANAGER, participants: [MANAGER, "m1", "m2", "m3"], tasks: [], status: "closed", closing_summary: "over" } });
	assert.deepEqual(route(tclosed, { kind: "thread_closed", seq: tclosed.seq, thread: "T2", by: MANAGER }), ["m1", "m2", "m3"]);
	assert.equal(lines(f, "m2").at(-1), "[T2] closed by manager: over");
});

test("F-26 delivery: held for an unspawned member until it spawns; steered into a mid-turn agent; returns a pending wait; queueTo never wakes", async () => {
	const { f, woken } = setup();
	f.members.set("m4", { ...f.members.get("m2")!, name: "m4", state: "unspawned" });
	const item = (line: string) => ({ seq: 1, kind: "post" as const, line, event: f.trace.events[0] ?? ({ kind: "note" } as Schema2Event) });
	deliverTo(f.rt, "m4", item("for m4"));
	assert.deepEqual(woken, [], "held: an unspawned member is not woken");
	assert.deepEqual(lines(f, "m4"), ["for m4"], "it arrives when it spawns (its loop drains the inbox)");
	f.agents.get("m3")!.running = true;
	deliverTo(f.rt, "m3", item("steer me"));
	assert.deepEqual(f.agents.get("m3")!.steeredTexts, ["[forum] New message:\nsteer me"]);
	assert.deepEqual(lines(f, "m3"), []);
	const waiting = waitFor(f.rt, "m1", 60, undefined);
	assert.equal(f.members.get("m1")!.state, "waiting", "a working member is waiting inside wait");
	queueTo(f.rt, "m1", item("queued"));
	deliverTo(f.rt, "m1", item("wake"));
	assert.equal(await waiting, "[forum] 2 new messages:\nqueued\nwake");
	assert.equal(f.members.get("m1")!.state, "working");
	const timeout = waitFor(f.rt, "m1", 30, undefined);
	await f.scheduler.advance(30_000);
	assert.match(await timeout, /^No forum message in 30 s\. Members: m1 working; m2 idle; m3 working; m4 not spawned\.$/);
	f.rt.stopped = "signal";
	deliverTo(f.rt, "m2", item("late"));
	assert.equal(lines(f, "m2").length, 0, "nothing is delivered once the trial is stopping");
});
