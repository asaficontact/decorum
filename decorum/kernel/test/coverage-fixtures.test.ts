// W4.13 at the handler level: one fixture rule per hook (test/fixtures/rules/fx.<hook>.ts), each value of each
// fixture called through the rule sandbox (testing.ts loadRuleFile + callHandler), with the kernel's own effect
// acceptance (F-11). Proves, for all 20 hooks, that the fixtures return what the scripted-trial coverage tests
// (test/coverage-bus.test.ts.pending, Q-M4-13 with the integrator) rely on: every (hook, effect) pair the hook
// table accepts is applied, and every pair it does not accept is discarded with `effect_not_accepted`.
//
// Raising each hook through the bus in a real trial needs the integrated M4 build (streams B and C wire the raise
// sites); those tests are parked in test/coverage-bus.test.ts.pending.

import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import type { EffectName, HookName } from "../src/api.ts";
import { EFFECTS, HOOKS } from "../src/api.ts";
import { RULE_TEXT_MAX_CHARS } from "../src/constants.ts";
import type { EventInit } from "../src/testing.ts";
import { callHandler, kernel, loadRuleFile, member, valuesOf } from "../src/testing.ts";

export const FIXTURES_DIR = join(import.meta.dirname, "fixtures", "rules");
const HOOK_EFFECTS = JSON.parse(readFileSync(join(import.meta.dirname, "..", "..", "evolver", "contracts", "hook-effects.json"), "utf8")).hooks as {
	readonly [hook: string]: readonly EffectName[];
};

/** The fixture rule key of a hook: `fx.` and the hook name with `_` for `.`. */
export const fixtureKey = (hook: HookName): string => `fx.${hook.replace(".", "_")}`;
/** What each fixture value returns, whatever the hook accepts. */
const RETURNS: { readonly [value: string]: EffectName | "throw" | "allow" } = {
	allow: "allow",
	refuse: "refuse",
	defer: "defer",
	notify: "notify",
	route: "route",
	long: "refuse",
	throw: "throw",
	state: "notify",
	state_all: "notify",
};
export const wrongEffect = (hook: HookName): EffectName => (hook === "message.route" ? "refuse" : "route");
export const accepts = (hook: HookName, effect: EffectName): boolean => effect === "allow" || HOOK_EFFECTS[hook]!.includes(effect);

/** An event a member (or the kernel, for task.start) causes, with the fields a handler reads. */
function eventFor(hook: HookName): EventInit<HookName> {
	const actor = hook === "task.start" || hook === "trial.start" || hook === "clock.tick" ? kernel() : member("m1");
	const base = { actor, task: "K1", thread: { id: "T2", type: "work" } } as const;
	if (hook === "message.route")
		return {
			...base,
			routing: { deliver: ["m2"], queue: ["m3"] },
			message: { kind: "post", seq: 7, thread: "T2", post: { id: "P1", author: "m1", at: "2026-12-02T12:00:00.000Z", kind: "note", mentions: [], chars: 2 } },
		} as EventInit<HookName>;
	return base as EventInit<HookName>;
}

const STATE = {
	plan: { revision: 1, submitted: true, tasks: [{ id: "K1", owner: "m1", state: "in_progress" as const, thread: "T2" }] },
	members: [{ name: "m1", current_task: "K1" }, { name: "m2" }, { name: "m3" }],
	threads: [{ id: "T1", type: "general" }, { id: "T2", type: "work", participants: ["m1"] }],
};

test("W4.13: every hook has exactly one fixture rule, fx.<hook>, that handles it (all 20)", () => {
	assert.equal(HOOKS.length, 20);
	for (const hook of HOOKS) {
		const file = join(FIXTURES_DIR, `${fixtureKey(hook)}.ts`);
		assert.ok(existsSync(file), `${file} is missing`);
		const rule = loadRuleFile(file);
		assert.equal(rule.key, fixtureKey(hook));
		assert.ok(Object.hasOwn(rule.on, hook), `${rule.key} handles ${hook}`);
		const others = Object.keys(rule.on).filter((h) => h !== hook);
		assert.deepEqual(others, hook === "clock.tick" ? ["tool.call"] : [], `${rule.key} handles only its hook`);
		assert.equal(rule.default, "allow", `${rule.key}: the default allows`);
		for (const v of ["allow", "refuse", "defer", "notify", "route", "wrong", "long", "throw"])
			assert.ok(valuesOf(rule).includes(v), `${rule.key} has the value ${v}`);
	}
});

for (const hook of HOOKS) {
	test(`W4.13 ${hook}: each value of ${fixtureKey(hook)}, called through the sandbox, is applied or discarded as the hook table says`, () => {
		const rule = loadRuleFile(join(FIXTURES_DIR, `${fixtureKey(hook)}.ts`));
		for (const value of (valuesOf(rule) as readonly string[]).filter((v) => v !== "loop")) {
			const o = callHandler(rule, hook, eventFor(hook), STATE, value);
			assert.ok(o.called, `${hook} ${value}: called`);
			const returned = value === "wrong" ? wrongEffect(hook) : RETURNS[value]!;
			const what = `${hook} ${value} -> ${returned}: ${JSON.stringify({ effects: o.effects, errors: o.errors })}`;
			if (returned === "throw") {
				assert.deepEqual(o.errors.map((e) => e.code), ["threw"], what);
				assert.equal(o.outcome, "allow", what);
				continue;
			}
			if (returned === "allow") {
				assert.deepEqual([o.outcome, o.errors.length], ["allow", 0], what);
				continue;
			}
			if (!accepts(hook, returned)) {
				assert.deepEqual(o.errors.map((e) => e.code), ["effect_not_accepted"], `discarded: ${what}`);
				assert.deepEqual(o.effects, [], `nothing applied: ${what}`);
				assert.equal(o.outcome, "allow", what);
				continue;
			}
			assert.deepEqual(o.errors, [], `applied: ${what}`);
			assert.deepEqual(o.effects.map((e) => e.effect), [returned], what);
			if (returned === "refuse") assert.equal(o.outcome, "refuse", what);
			if (returned === "defer") assert.deepEqual([o.outcome, o.deferral?.approver], ["defer", "manager"], what);
			if (returned === "notify") assert.deepEqual(o.notifications.map((n) => n.agents), [["manager"]], what);
			if (returned === "route") assert.deepEqual([o.routing?.deliver, o.routing?.queue], [["m2", "m3"], []], what);
			if (value === "long") assert.equal(o.reason!.length, RULE_TEXT_MAX_CHARS, `the reason is cut to RULE_TEXT_MAX_CHARS: ${what}`);
		}
	});
}

test("W4.13: across the fixtures every accepted (hook, effect) pair is applied and every other pair discarded (handler level of Q-M4-13)", () => {
	const applied = new Set<string>();
	const discarded = new Set<string>();
	for (const hook of HOOKS) {
		const rule = loadRuleFile(join(FIXTURES_DIR, `${fixtureKey(hook)}.ts`));
		for (const value of (valuesOf(rule) as readonly string[]).filter((v) => v !== "loop")) {
			const o = callHandler(rule, hook, eventFor(hook), STATE, value);
			for (const e of o.effects) applied.add(`${hook} ${e.effect}`);
			if (o.effects.length === 0 && o.errors.length === 0) applied.add(`${hook} allow`);
			if (o.errors.some((e) => e.code === "effect_not_accepted")) discarded.add(`${hook} ${value === "wrong" ? wrongEffect(hook) : RETURNS[value]}`);
		}
	}
	const missingApplied: string[] = [];
	const missingDiscarded: string[] = [];
	for (const hook of HOOKS)
		for (const effect of EFFECTS) {
			if (accepts(hook, effect) && !applied.has(`${hook} ${effect}`)) missingApplied.push(`${hook} ${effect}`);
			if (!accepts(hook, effect) && !discarded.has(`${hook} ${effect}`)) missingDiscarded.push(`${hook} ${effect}`);
		}
	assert.deepEqual(missingApplied, []);
	assert.deepEqual(missingDiscarded, []);
});

test("W4.13 / S-1 to S-11: fx.tool_call state_all reads every state view field and helper", () => {
	const rule = loadRuleFile(join(FIXTURES_DIR, "fx.tool_call.ts"));
	const o = callHandler(rule, "tool.call", { actor: member("m1"), tool: "write" }, STATE, "state_all");
	assert.deepEqual(o.errors, []);
	const text = o.notifications[0]!.text;
	const fields = ["clock", "manager", "limits", "plan", "members", "threads", "usage", "requests", "decisions", "rulebook", "posts", "toolCalls", "effects", "task", "thread", "member", "tasksOf", "dependentsOf", "openDependencies", "ownersOfFile", "minutesSince"];
	assert.equal(text, `fx.tool_call state: ${fields.map((f) => `${f}=ok`).join(" ")}`);
});

test("Q-M4-21 fixture: fx.tool_call loop is stopped by the sandbox (rule error timeout); its default allows", () => {
	const rule = loadRuleFile(join(FIXTURES_DIR, "fx.tool_call.ts"));
	const o = callHandler(rule, "tool.call", { actor: member("m1"), tool: "read" }, STATE, "loop");
	assert.deepEqual([o.outcome, o.errors.map((e) => e.code)], ["allow", ["timeout"]]);
	assert.deepEqual(callHandler(rule, "tool.call", { actor: member("m1"), tool: "read" }, STATE, "allow").errors, []);
});
