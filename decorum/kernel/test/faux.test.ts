// W4.18 unit tests of src/faux.ts: agent identification by the TP-10 marker (with the comparison-mode fallbacks), the
// turn a script sees, and the smoke (C-10) and deadlock (C-11) scripts' decisions, driven with hand-made pi contexts.
// The scripts' whole trials need the integrated forum v2 kernel: test/rules-behaviour-smoke.test.ts.pending.

import assert from "node:assert/strict";
import { test } from "node:test";
import type { Context } from "@earendil-works/pi-ai";
import { agentMarker } from "../src/constants.ts";
import {
	DEADLOCK_PLAN,
	DEADLOCK_RELEASE,
	SMOKE_PLAN,
	currentBrief,
	deadlockManager,
	deadlockMember,
	fauxResponder,
	identifyAgent,
	settled,
	smokeManager,
	smokeMember,
	taskStates,
	turnOf,
	undecidedRequests,
} from "../src/faux.ts";
import type { FauxAction, FauxCall, FauxTurn } from "../src/faux.ts";

type Msg = Context["messages"][number];
const user = (text: string): Msg => ({ role: "user", content: text, timestamp: 0 }) as Msg;
const assistantCall = (name: string, args: object): Msg =>
	({ role: "assistant", content: [{ type: "toolCall", id: `c${Math.random()}`, name, arguments: args }], stopReason: "toolUse" }) as unknown as Msg;
const result = (toolName: string, text: string, isError = false): Msg =>
	({ role: "toolResult", toolCallId: "x", toolName, content: [{ type: "text", text }], isError, timestamp: 0 }) as unknown as Msg;
const ctx = (systemPrompt: string, messages: Msg[] = []): Context => ({ systemPrompt, messages }) as Context;

const first = (a: FauxAction): FauxCall => {
	assert.ok("calls" in a, `expected a tool call, got ${JSON.stringify(a)}`);
	return a.calls[0]!;
};
const turn = (agent: string, role: "manager" | "member", messages: Msg[]): FauxTurn => turnOf(ctx(agentMarker(agent, role), messages), agent, role);

test("identifyAgent: the TP-10 marker anywhere in the system prompt names the agent and its role", () => {
	assert.deepEqual(identifyAgent(ctx(`You lead.\n${agentMarker("manager", "manager")}\n\npi appended this`)), { kind: "forum", name: "manager", role: "manager" });
	assert.deepEqual(identifyAgent(ctx(`Persona.\n${agentMarker("m2", "member")}`)), { kind: "forum", name: "m2", role: "member" });
	// the marker wins over any wording
	assert.deepEqual(identifyAgent(ctx(`worker "w9" ... You are "authority"\n${agentMarker("m1", "member")}`)), { kind: "forum", name: "m1", role: "member" });
	// not a marker unless it is the whole line
	assert.notEqual(identifyAgent(ctx(`say ${agentMarker("m1", "member")} inline`)).kind, "forum");
});

test("identifyAgent: comparison-mode agents (no marker) keep their fallbacks", () => {
	assert.deepEqual(identifyAgent(ctx("Work in /tmp/x/worktrees/w2 on the task.")), { kind: "coder", name: "w2" });
	assert.deepEqual(identifyAgent(ctx("Read the reports.", [user("Context from other agents:\n--- w1 ---\n...")])), { kind: "reader", name: "reader" });
	assert.deepEqual(identifyAgent(ctx("Solve the task.")), { kind: "single", name: "single" });
});

test("turnOf: step, the calls made so far and the last tool results", () => {
	const t = turn("m1", "member", [user("[brief] Task K1: x"), assistantCall("write", { path: "a" }), result("write", "ok"), assistantCall("bash", { command: "ls" }), result("bash", "boom", true)]);
	assert.equal(t.step, 2);
	assert.deepEqual(t.made, [{ tool: "write", input: { path: "a" } }, { tool: "bash", input: { command: "ls" } }]);
	assert.deepEqual(t.lastResults, [{ tool: "bash", text: "boom", isError: true }]);
	assert.match(t.seen, /\[brief\] Task K1/);
});

test("script helpers: briefs, task states, requests", () => {
	assert.deepEqual(currentBrief("[brief] Task K1: a\n\nYou own this task. Its thread is T2 (work).\n...\n[brief] Task K4: b\nYou own this task."), { task: "K4", thread: null });
	assert.deepEqual(currentBrief("[brief] Task K3: c\n\nYou own this task. Its thread is T4 (work)."), { task: "K3", thread: "T4" });
	assert.equal(currentBrief("nothing"), null);
	const seen = "K1 Smoke file K1 in_progress m1\nK2 Smoke file K2 pending m2\n[forum] New message:\n[K1] closed by m1: done\nK3 x stalled m3";
	assert.deepEqual(Object.fromEntries(taskStates(seen)), { K1: "closed", K2: "pending", K3: "stalled" });
	assert.equal(settled(seen, ["K1", "K3"]), true);
	assert.equal(settled(seen, ["K1", "K2"]), false);
	const t = turn("manager", "manager", [user("[R1] m2 asks to close K2. Rule: task.close. Answer with decide.\n[R2] m3 asks to open a thread. Rule: thread.create. Answer with decide."), assistantCall("decide", { request: "R1", decision: "approve" })]);
	assert.deepEqual(undecidedRequests(t), ["R2"]);
});

test("--faux smoke (C-10): the manager checks the tools, submits the plan, waits, then commits, closes the threads and ends", () => {
	const m = (msgs: Msg[]) => smokeManager(turn("manager", "manager", msgs));
	assert.deepEqual(m([user("Do the task.")]), { calls: [{ tool: "grep", input: { pattern: "a", limit: 1 } }, { tool: "find", input: { pattern: "*", limit: 1 } }] });
	const afterGrep = [user("Do the task."), assistantCall("grep", {}), result("grep", ""), result("find", "")];
	assert.deepEqual(m(afterGrep), { calls: [{ tool: "submit_plan", input: SMOKE_PLAN }] });
	assert.equal(SMOKE_PLAN.tasks.length, 3);
	assert.deepEqual(SMOKE_PLAN.team.map((x) => [x.name, x.role_card]), [["m1", "implementer"], ["m2", "implementer"], ["m3", "tester"]]);
	assert.deepEqual(SMOKE_PLAN.tasks.map((x) => [x.owner, x.depends_on]), [["m1", []], ["m2", []], ["m3", ["K1"]]]);
	assert.deepEqual(SMOKE_PLAN.threads.map((x) => [x.type, x.tasks]), [["work", ["K1"]], ["work", ["K2"]], ["work", ["K3"]]]);
	const planned = [...afterGrep, assistantCall("submit_plan", SMOKE_PLAN), result("submit_plan", "Plan accepted: K1, K2, K3; threads T2, T3, T4.")];
	assert.deepEqual(m(planned), { calls: [{ tool: "wait", input: { timeout_sec: 600 } }] });
	const waited = [...planned, assistantCall("wait", {}), result("wait", "[forum] New message:\n[K1] closed by m1: Wrote it.")];
	assert.deepEqual(m(waited), { calls: [{ tool: "list_tasks", input: {} }] });
	const allClosed = [...waited, assistantCall("list_tasks", {}), result("list_tasks", "K1 Smoke file K1 closed m1\nK2 Smoke file K2 closed m2\nK3 Smoke file K3 closed m3")];
	const commit = m(allClosed);
	assert.equal("calls" in commit && commit.calls[0]!.tool, "bash");
	const committed = [...allClosed, assistantCall("bash", first(commit).input), result("bash", "abc manager: smoke")];
	assert.deepEqual(m(committed), { calls: ["T2", "T3", "T4"].map((id) => ({ tool: "close_thread", input: { thread: id, summary: "Work done." } })) });
	const closed = [...committed, assistantCall("close_thread", { thread: "T2" }), assistantCall("close_thread", { thread: "T3" }), assistantCall("close_thread", { thread: "T4" })];
	assert.ok("text" in m(closed));
	// under the leave policy the manager does not commit
	const leave = smokeManager(turnOf(ctx(`Nobody commits in this trial.\n${agentMarker("manager", "manager")}`, allClosed), "manager", "manager"));
	assert.equal("calls" in leave && leave.calls[0]!.tool, "close_thread");
	// a request is approved before anything else
	const asked = [...planned, assistantCall("wait", {}), result("wait", "[R1] m1 asks to close K1. Rule: task.close. Answer with decide.")];
	assert.deepEqual(m(asked), { calls: [{ tool: "decide", input: { request: "R1", decision: "approve" } }] });
});

test("--faux smoke (C-10): a member writes its file, checks it, posts in its thread and closes with evidence", () => {
	const brief = user("[brief] Task K2: Smoke file K2\n\nYou own this task. Its thread is T3 (work).");
	const steps: Msg[] = [brief];
	const tools: string[] = [];
	for (let i = 0; i < 5; i++) {
		const a = smokeMember(turn("m2", "member", steps));
		if ("text" in a) break;
		const c = a.calls[0]!;
		tools.push(c.tool);
		if (c.tool === "post") assert.equal(c.input.thread, "T3");
		if (c.tool === "close_task") assert.ok(String(c.input.evidence).length >= 20, "evidence passes task.close: evidence");
		steps.push(assistantCall(c.tool, c.input), result(c.tool, "ok"));
	}
	assert.deepEqual(tools, ["write", "bash", "post", "close_task"]);
	assert.ok("text" in smokeMember(turn("m2", "member", steps)));
});

test("--faux deadlock (C-11): members wait on each other; the manager releases them only after a wait the quiescence wake returned", () => {
	const m = (msgs: Msg[]) => deadlockManager(turn("manager", "manager", msgs));
	assert.deepEqual(m([user("go")]), { calls: [{ tool: "submit_plan", input: DEADLOCK_PLAN }] });
	const planned = [user("go"), assistantCall("submit_plan", {}), result("submit_plan", "ok")];
	assert.equal(first(m(planned)).tool, "wait");
	// the wait that brings K3's close is not the quiescence wake: wait again
	const k3 = [...planned, assistantCall("wait", {}), result("wait", "[forum] New message:\n[K3] closed by m3: Trivial task closed.")];
	assert.equal(first(m(k3)).tool, "wait");
	// the next wait returns with nothing from the members: the quiescence wake
	const woken = [...k3, assistantCall("wait", {}), result("wait", "Every live member is waiting.")];
	assert.deepEqual(m(woken), { calls: [{ tool: "post", input: { thread: "T1", text: `@m1 @m2 ${DEADLOCK_RELEASE}` } }] });
	const released = [...woken, assistantCall("post", { text: `@m1 @m2 ${DEADLOCK_RELEASE}` }), result("post", "Posted P3 in T1.")];
	assert.equal(first(m(released)).tool, "wait");
	assert.ok("text" in m([...released, assistantCall("wait", {}), result("wait", "[K1] closed by m1: x\n[K2] closed by m2: y")]));

	const brief = user("[brief] Task K1: Wait for m2\n\nYou own this task.");
	const mem = (msgs: Msg[]) => deadlockMember(turn("m1", "member", msgs));
	assert.deepEqual(mem([brief]), { calls: [{ tool: "post", input: { thread: "T1", text: "@m2 I wait for you before I close K1." } }] });
	const posted = [brief, assistantCall("post", {}), result("post", "Posted")];
	assert.deepEqual(mem(posted), { calls: [{ tool: "wait", input: { timeout_sec: 1800 } }] });
	const rel = [...posted, assistantCall("wait", {}), result("wait", `[T1] manager: @m1 @m2 ${DEADLOCK_RELEASE}`)];
	assert.equal(first(mem(rel)).tool, "close_task");
});

test("fauxResponder: forum agents get their script (a member without one is told so); comparison agents their smoke", () => {
	const respond = fauxResponder({ manager: () => ({ text: "manager here" }), members: { m1: () => ({ calls: [{ tool: "ls", input: {} }] }) } });
	const text = (m: ReturnType<typeof respond>) => m.content.map((b) => ("text" in b ? b.text : `call:${(b as { name: string }).name}`)).join("");
	assert.equal(text(respond(ctx(agentMarker("manager", "manager")))), "manager here");
	assert.equal(text(respond(ctx(agentMarker("m1", "member")))), "call:ls");
	assert.equal(text(respond(ctx(agentMarker("m7", "member")))), "(no script for m7)");
	assert.equal(text(respond(ctx("Solve the task."))), "call:write");
});
