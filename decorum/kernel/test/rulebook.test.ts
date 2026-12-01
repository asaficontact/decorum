// The phase 1 rulebook (W4.2 to W4.4, W4.8 parsing; stream A): validation R-17 to R-22 with the YAML 1.1/1.2
// ambiguity check (Q-M4-1), `rulebook complete` (R-24), `--set` (R-25, Q-M4-9), `--rule-mode` parsing (K-7a,
// Q-M4-6), role cards and playbook (C-5, C-8, Q-M4-19 load errors), scope resolution with object values (R-5 to
// R-8b, R-12; Q-M4-2). Every error is a RuleConfigError naming the file (or flag) and the key (exit 2, K-8).
import assert from "node:assert/strict";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { after, test } from "node:test";
import type { HookName, RulebookView } from "../src/api.ts";
import { DESCRIBE_MAX_CHARS } from "../src/constants.ts";
import { KERNEL_CONFIG, KERNEL_OPTIONS } from "../src/options.ts";
import {
	RuleConfigError,
	completeRulebook,
	loadForumVersion,
	parseRoleCard,
	parseRuleModes,
	parseSetEntry,
	resolveValue,
	specProblem,
	validateDeclaration,
	valueProblem,
	valuesOfSpec,
	yamlAmbiguity,
	type RuleDeclaration,
} from "../src/registry.ts";
import { loadRuleFile, type SandboxRule } from "../src/sandbox.ts";

const BASE = join(import.meta.dirname, "..", "..", "versions", "v000-base");
const BASE_YAML = readFileSync(join(BASE, "rulebook.yaml"), "utf8");
const TMP = mkdtempSync(join(tmpdir(), "decorum-rulebook-"));
after(() => rmSync(TMP, { recursive: true, force: true }));

// The base rules load once through the sandbox; copies of the version reuse them by file name.
const loaded = new Map<string, SandboxRule>();
const load = (file: string): SandboxRule => {
	const name = basename(file);
	if (!loaded.has(name)) loaded.set(name, loadRuleFile(join(BASE, "rules", name)));
	return loaded.get(name)!;
};

let n = 0;
/** A copy of v000-base (rule tests left out) with files replaced: name -> text. */
function version(files: Record<string, string> = {}): string {
	const dir = join(TMP, `v${++n}`);
	cpSync(BASE, dir, { recursive: true, filter: (src) => !src.endsWith(".test.ts") });
	for (const [name, text] of Object.entries(files)) writeFileSync(join(dir, name), text);
	return dir;
}
const withYaml = (edit: (yaml: string) => string) => version({ "rulebook.yaml": edit(BASE_YAML) });
const open = (dir: string, set: string[] = [], ruleModes: string[] = []) => loadForumVersion(dir, { ...KERNEL_CONFIG, set, ruleModes, load });

function configError(f: () => unknown): RuleConfigError {
	try {
		f();
	} catch (e) {
		assert.ok(e instanceof RuleConfigError, String(e));
		return e;
	}
	assert.fail("no configuration error");
}
/** The load error of a version whose rulebook.yaml is `edit(base)`: names rulebook.yaml and the key. */
function rulebookError(edit: (yaml: string) => string, key: string | null, re: RegExp): RuleConfigError {
	const dir = withYaml(edit);
	const e = configError(() => open(dir));
	assert.ok(e.message.startsWith(join(dir, "rulebook.yaml")), e.message);
	assert.equal(e.file, join(dir, "rulebook.yaml"));
	if (key !== null) assert.equal(e.key, key, e.message);
	assert.match(e.message, re);
	return e;
}

test("v000-base (base-1) loads with the kernel options: 19 rules, base values, two thread types, four role cards, playbook", () => {
	const v = open(BASE);
	assert.equal(v.registry.rules.length, 19);
	assert.equal(v.rulebook.name, "base-1");
	assert.deepEqual(v.rulebook.limits, { usd_per_trial: 10, wall_clock_sec: 9000 });
	assert.equal(Object.keys(v.rulebook.forum).length, 19, "nineteen forum keys, four of them kernel options");
	for (const o of ["workspace", "team.spawn", "member.idle_turns", "request.timeout_sec"]) assert.ok(Object.hasOwn(v.rulebook.forum, o), o);
	assert.deepEqual(Object.keys(v.rulebook.thread_types), ["general", "work"]);
	assert.equal(v.rulebook.thread_types.general!.auto_open, true);
	assert.deepEqual(v.overrides, {});
	assert.deepEqual(v.ruleModes, { rule_mode: "enforce", rule_modes: {} });
	assert.deepEqual([...v.roleCards.keys()], ["implementer", "investigator", "reviewer", "tester"]);
	assert.equal(v.roleCards.get("reviewer")!.tools, "no_edit");
	assert.equal(v.roleCards.get("implementer")!.tools, "inherit");
	assert.deepEqual(v.roleCards.get("tester")!.thread_types, [], "base cards declare thread_types: [] (accepted)");
	assert.match(v.roleCards.get("tester")!.body, /^You write and run tests\./);
	assert.ok(v.playbook.manager.length > 0 && v.playbook.member.length > 0);
	// The kernel options are required: a caller that forgets them is told how to pass them.
	assert.throws(() => loadForumVersion(BASE, { set: [], ruleModes: [], load }), /KERNEL_CONFIG/);
});

test("Q-M4-1: each invalid rulebook fails naming the file and the key", () => {
	const nine = Array.from({ length: 9 }, (_, i) => `  t${i}:\n    description: T.\n    auto_open: false\n    auto_join: false\n    thread.join: open\n    thread.notify: all\n    thread.tools: inherit\n    thread.max_members: null\n`).join("");
	const cases: Array<[string, (y: string) => string, string | null, RegExp]> = [
		["missing forum key", (y) => y.replace(/^  task\.start: any.*\n/m, ""), "task.start", /forum\.task\.start: missing .*R-18/],
		["missing thread-type key", (y) => y.replace(/^    thread\.notify: all\n/m, ""), "thread.notify", /thread_types\.work\.thread\.notify: missing \(R-18\)/],
		["unknown section", (y) => `${y}extras: 1\n`, "extras", /unknown top-level section "extras" \(R-17\)/],
		["unknown key", (y) => y.replace(/^forum:\n/m, "forum:\n  task.nope: x\n"), "task.nope", /forum\.task\.nope: unknown key.*\(R-17\)/],
		["value outside the schema", (y) => y.replace(/task\.close: self /, "task.close: never"), "task.close", /forum\.task\.close: "never" is not one of self, evidence, manager \(R-17\)/],
		["forum-only key under a thread type", (y) => y.replace(/^    thread\.notify: all\n/m, "    thread.notify: all\n    team.max: 3\n"), "team.max", /thread_types\.work\.team\.max: a forum-only key cannot be set under a thread type \(R-19\)/],
		["nine thread types", (y) => y.replace(/^thread_types:\n/m, `thread_types:\n${nine}`), "thread_types", /11 thread types, more than 8 \(R-20\)/],
		["zero thread types", (y) => y.replace(/^thread_types:\n[\s\S]*?\nnorms/m, "thread_types: {}\nnorms"), "thread_types", /at least one thread type is required \(R-20\)/],
		["two auto-opened types", (y) => y.replace(/auto_open: false/, "auto_open: true"), "auto_open", /general and work both set auto_open: true.*\(R-21\)/],
		["invalid type name", (y) => y.replace(/^  work:/m, "  Work:"), "Work", /"Work" is not a valid thread type name.*R-20\)/],
		["team.min above team.max", (y) => y.replace(/team\.min: 3 /, "team.min: 7 "), "team.min", /forum\.team\.min \(7\) is above forum\.team\.max \(6\) \(R-22\)/],
		["team.max_live below 1", (y) => y.replace(/team\.max_live: 4 /, "team.max_live: 0 "), "team.max_live", /forum\.team\.max_live: 0 is below the minimum 1/],
		["type description over 300", (y) => y.replace(/description: Discussion of one/, `description: ${"x".repeat(290)} Discussion of one`), "description", /thread_types\.work\.description: \d+ characters, more than 300 \(R-13\)/],
		["auto_open missing", (y) => y.replace(/^    auto_open: false\n/m, ""), "auto_open", /thread_types\.work\.auto_open: missing/],
		["auto_join not a bool", (y) => y.replace(/auto_join: false/, 'auto_join: "no"'), "auto_join", /thread_types\.work\.auto_join: "no" is not true or false/],
		["missing limits", (y) => y.replace(/^limits:\n.*\n.*\n/m, ""), "limits", /limits: missing/],
		["one limit missing", (y) => y.replace(/^  wall_clock_sec: 9000\n/m, ""), "limits.wall_clock_sec", /limits\.wall_clock_sec: missing/],
		["missing norms", (y) => y.replace(/^norms: ""\n/m, ""), "norms", /norms: missing/],
		["missing kernel option", (y) => y.replace(/^  team\.spawn: .*\n/m, ""), "team.spawn", /forum\.team\.spawn: missing/],
		["kernel option out of range", (y) => y.replace(/member\.idle_turns: 3 /, "member.idle_turns: 0 "), "member.idle_turns", /forum\.member\.idle_turns: 0 is below the minimum 1/],
		["request timeout under 30", (y) => y.replace(/request\.timeout_sec: 600/, "request.timeout_sec: 10"), "request.timeout_sec", /below the minimum 30/],
		["kernel option value", (y) => y.replace(/workspace: shared /, "workspace: private"), "workspace", /forum\.workspace: "private" is not one of shared, isolated/],
		["thread-type option under forum", (y) => y.replace(/^forum:\n/m, "forum:\n  auto_join: true\n"), "auto_join", /forum\.auto_join: a thread-type-only key cannot be set under forum/],
	];
	for (const [what, edit, key, re] of cases) {
		try {
			rulebookError(edit, key, re);
		} catch (e) {
			throw new Error(`${what}: ${(e as Error).message}`);
		}
	}
});

test("Q-M4-1: an unquoted scalar YAML 1.1 and 1.2 read differently is refused naming the key; quoted it is a string", () => {
	rulebookError((y) => y.replace(/task\.files: none/, "task.files: off "), "forum.task.files", /forum\.task\.files: the unquoted value off is a boolean in YAML 1\.1, a string in YAML 1\.2/);
	rulebookError((y) => y.replace(/team\.max: 6 /, "team.max: 010"), "forum.team.max", /forum\.team\.max: the unquoted value 010 is an octal number in YAML 1\.1/);
	rulebookError((y) => y.replace(/team\.max: 6 /, "team.max: 1_000"), "forum.team.max", /1_000 is a number in YAML 1\.1, a string in YAML 1\.2/);
	rulebookError((y) => y.replace(/description: Discussion of one or more tasks between their owners and the manager\./, "description: yes"), "thread_types.work.description", /the unquoted value yes is a boolean in YAML 1\.1/);
	rulebookError((y) => y.replace(/team\.max: 6 /, "team.max: 1:30"), "forum.team.max", /base-60/);
	// Quoted, "off" is the string off: refused here only as a value outside task.files's spec.
	rulebookError((y) => y.replace(/task\.files: none/, 'task.files: "off"'), "task.files", /"off" is not one of none, owned/);
	for (const s of ["y", "Yes", "NO", "on", "OFF", "010", "0b101", "0o17", "1_000", "1:30", "1e3", "2026-12-01"]) assert.notEqual(yamlAmbiguity(s), null, s);
	for (const s of ["shared", "true", "false", "null", "0", "10", "600", "-1", "1.5", "on_assign", "deps_done"]) assert.equal(yamlAmbiguity(s), null, s);
});

test("Q-M4-1: a rule key whose last segment is test is refused (layouts.md 2.2)", () => {
	const decl = (key: string): RuleDeclaration => ({
		key, scope: ["forum"], enforcement: "prevented", value: { kind: "bool" }, default: false,
		describe: { true: "On.", false: "Off." }, describe_is_function: false, on_is_object: true, hooks: [], bad_handlers: [],
	});
	assert.match(configError(() => validateDeclaration(decl("task.test"), null, () => "")).message, /the last segment may not be "test"/);
	assert.match(configError(() => validateDeclaration(decl("test"), null, () => "")).message, /the last segment may not be "test"/);
	assert.equal(validateDeclaration(decl("task.tests"), null, () => "").key, "task.tests");
	assert.match(configError(() => validateDeclaration(decl(`a.${"b".repeat(64)}`), null, () => "")).message, /longer than 64 characters/);
});

test("R-24 rulebook complete: fills only missing keys from the defaults, keeps the others, checks, and is idempotent", () => {
	const dir = withYaml((y) =>
		y
			.replace(/^  team\.spawn: .*\n/m, "")
			.replace(/^  task\.close: self .*\n/m, "")
			.replace(/team\.min: 3 /, "team.min: 2 ")
			.replace(/^    thread\.notify: all\n/m, "")
			.replace(/^    auto_join: false\n/m, "")
			.replace(/^norms: ""\n/m, ""),
	);
	const text = completeRulebook(dir, { ...KERNEL_CONFIG, load });
	assert.match(text, /^  team\.spawn: on_assign$/m, "a missing kernel option takes its default");
	assert.match(text, /^  task\.close: self$/m, "a missing rule key takes its rule's default");
	assert.match(text, /^  team\.min: 2$/m, "a present value is kept");
	assert.match(text, /^norms: ""$/m);
	const work = text.slice(text.indexOf("  work:"));
	assert.match(work, /^    thread\.notify: all$/m);
	assert.match(work, /^    auto_join: false$/m);
	// canonical order: forum keys sorted, thread type fields first
	const forum = text.slice(text.indexOf("forum:\n") + 7, text.indexOf("\n\nthread_types:")).split("\n").map((l) => l.trim().split(":")[0]!);
	assert.deepEqual(forum, [...forum].sort());
	// the output is a valid rulebook, and completing it again changes nothing
	const again = version({ "rulebook.yaml": text });
	open(again);
	assert.equal(completeRulebook(again, { ...KERNEL_CONFIG, load }), text);
	assert.equal(completeRulebook(BASE, { ...KERNEL_CONFIG, load }), completeRulebook(version({ "rulebook.yaml": completeRulebook(BASE, { ...KERNEL_CONFIG, load }) }), { ...KERNEL_CONFIG, load }));
	// a key with no default (a thread type's description) stays an error
	const noDesc = withYaml((y) => y.replace(/^    description: Discussion.*\n/m, ""));
	assert.match(configError(() => completeRulebook(noDesc, { ...KERNEL_CONFIG, load })).message, /thread_types\.work\.description: missing/);
	// an ambiguous value is quoted in the output
	const quoted = withYaml((y) => y.replace(/task\.files: none/, 'task.files: "none"'));
	assert.match(completeRulebook(quoted, { ...KERNEL_CONFIG, load }), /^  task\.files: none$/m);
});

test("R-25 --set: forum, thread type and limits values, validated like the file, recorded and described", () => {
	const v = open(BASE, ["forum.team.max=4", "thread_types.work.thread.notify=digest", "limits.usd_per_trial=2.5", "forum.team.max=4"]);
	assert.equal(v.rulebook.forum["team.max"], 4);
	assert.equal(v.rulebook.thread_types.work!["thread.notify"], "digest");
	assert.equal(v.rulebook.limits.usd_per_trial, 2.5);
	assert.deepEqual(v.overrides, { "forum.team.max": 4, "thread_types.work.thread.notify": "digest", "limits.usd_per_trial": 2.5 });
	assert.match(v.rulebook.description, /\(set for this run: forum\.team\.max=4, thread_types\.work\.thread\.notify=digest, limits\.usd_per_trial=2\.5\)$/);
	assert.equal(open(BASE, ["forum.team.max=null"]).rulebook.forum["team.max"], null);
	const bad: Array<[string[], RegExp]> = [
		[["forum.team.max=lots"], /forum\.team\.max: "lots" is not an integer/],
		[["forum.team.min=9"], /forum\.team\.min \(9\) is above forum\.team\.max \(6\) \(R-22\)/],
		[["forum.task.nope=1"], /forum\.task\.nope: unknown key/],
		[["forum.team.max=4", "forum.team.max=5"], /forum\.team\.max is set twice with different values/],
		[["name=x"], /only forum\.<key>, thread_types\.<type>\.<key> and limits\.<key> can be set/],
		[["forum.team.max"], /expected <section>\.<key>=<value>/],
		[["forum.team.max="], /no value/],
		[["forum.task.files=off"], /forum\.task\.files: the unquoted value off is a boolean in YAML 1\.1/],
		[["thread_types.work.team.max=3"], /forum-only key cannot be set under a thread type/],
		[["thread_types.new.thread.notify=all"], /thread_types\.new\.description: missing/],
		[["limits.usd_per_trial=0"], /limits\.usd_per_trial: 0 is not a number > 0 or null/],
		[["limits.tokens=5"], /limits\.tokens: unknown limit/],
		[["forum.team.max=[1, 2]"], /is not a value/],
	];
	for (const [set, re] of bad) assert.match(configError(() => open(BASE, set)).message, re, set.join(" "));
	assert.deepEqual(parseSetEntry("thread_types.general.auto_open=false"), { path: "thread_types.general.auto_open", section: "thread_types", type: "general", key: "auto_open", value: false });
	assert.deepEqual(parseSetEntry("forum.x.window={ count: 3, every: true }").value, { count: 3, every: true });
	assert.match(configError(() => parseSetEntry("forum.x.window={ n: 3 }")).message, /forum\.x\.window\.n: the unquoted value n is a boolean in YAML 1\.1/);
});

test("K-7a --rule-mode: enforce, describe_only (all or per rule, repeated); unknown key, kernel option, all=silent and other forms refused", () => {
	const keys = ["task.close", "task.start", "thread.join"];
	assert.deepEqual(parseRuleModes([], keys), { rule_mode: "enforce", rule_modes: {} });
	assert.deepEqual(parseRuleModes(["enforce"], keys), { rule_mode: "enforce", rule_modes: {} });
	assert.deepEqual(parseRuleModes(["all=enforce"], keys), { rule_mode: "enforce", rule_modes: {} });
	const every = { rule_mode: "describe_only", rule_modes: { "task.close": "describe_only", "task.start": "describe_only", "thread.join": "describe_only" } };
	assert.deepEqual(parseRuleModes(["all=describe_only"], keys), every);
	assert.deepEqual(parseRuleModes(["describe_only"], keys), every);
	assert.deepEqual(parseRuleModes(["all=describe_only", "task.close=describe_only"], keys), every, "a key beside all=describe_only changes nothing");
	assert.deepEqual(parseRuleModes(["thread.join=describe_only"], keys), { rule_mode: "per_rule", rule_modes: { "thread.join": "describe_only" } });
	assert.deepEqual(parseRuleModes(["all=enforce", "thread.join=describe_only", "task.close=describe_only"], keys), {
		rule_mode: "per_rule",
		rule_modes: { "task.close": "describe_only", "thread.join": "describe_only" },
	});
	const bad: Array<[string[], RegExp]> = [
		[["all=silent"], /silent mode is not available in phase 1 \(P2\)/],
		[["task.nope=describe_only"], /the version has no rule "task\.nope" \(unknown rule key/],
		[["workspace=describe_only"], /"workspace" is a kernel option; only a rule can be made describe-only/],
		[["task.close=enforce"], /a single rule can only be set to describe_only/],
		[["task.close=silent"], /a single rule can only be set to describe_only/],
		[["all=enforce", "all=describe_only"], /cannot be combined/],
		[["loud"], /expected all=enforce, all=describe_only or <rule-key>=describe_only/],
		[["all=loud"], /expected all=enforce/],
	];
	for (const [entries, re] of bad) assert.match(configError(() => parseRuleModes(entries, keys, ["workspace"])).message, re, entries.join(" "));
	// Through the version: the summary's map names every rule key of the version under all=describe_only.
	const v = open(BASE, [], ["all=describe_only"]);
	assert.equal(Object.keys(v.ruleModes.rule_modes).length, 19);
	assert.deepEqual(open(BASE, [], ["task.close=describe_only", "thread.join=describe_only"]).ruleModes, {
		rule_mode: "per_rule",
		rule_modes: { "task.close": "describe_only", "thread.join": "describe_only" },
	});
	assert.match(configError(() => open(BASE, [], ["task.verify=describe_only"])).message, /no rule "task\.verify"/);
});

test("C-5, C-8 (Q-M4-19 load errors): a malformed card, an unknown tools value or an unknown thread type is a configuration error naming the card", () => {
	const card = (front: string, body = "Persona.\n") => `---\n${front}\n---\n${body}`;
	const ok = parseRoleCard(card("name: tester\nwhen_to_use: Tests.\ntools: inherit\nthread_types: [work]"), "/v/team/tester.md", ["general", "work"]);
	assert.deepEqual(ok, { name: "tester", when_to_use: "Tests.", tools: "inherit", thread_types: ["work"], body: "Persona." });
	assert.equal(parseRoleCard(card("name: tester\nwhen_to_use: Tests."), "/v/team/tester.md", ["work"]).tools, "inherit", "tools defaults to inherit");
	const cases: Array<[string, string, RegExp]> = [
		["no front matter", "name: tester\n", /starts with YAML front matter/],
		["unclosed front matter", "---\nname: tester\nwhen_to_use: x\n", /starts with YAML front matter/],
		["not YAML", card("name: [tester"), /not valid YAML/],
		["unknown tools", card("name: tester\nwhen_to_use: x\ntools: everything"), /tools: "everything" is not one of inherit, no_edit/],
		["unknown thread type", card("name: tester\nwhen_to_use: x\nthread_types: [debate]"), /thread_types: "debate" is not a thread type of the rulebook/],
		["name not the file", card("name: checker\nwhen_to_use: x"), /does not match the file name/],
		["no when_to_use", card("name: tester"), /when_to_use: must be a non-empty string/],
		["unknown field", card("name: tester\nwhen_to_use: x\nmodel: big"), /unknown front matter field "model"/],
	];
	for (const [what, text, re] of cases) {
		const e = configError(() => parseRoleCard(text, "/v/team/tester.md", ["general", "work"]));
		assert.ok(e.message.startsWith("/v/team/tester.md: "), `${what}: ${e.message}`);
		assert.match(e.message, re, what);
		assert.match(e.message, /\(C-8\)/, what);
	}
	// Through the version folder: start-up fails naming the card; a --set thread type removed from... the card's type must exist.
	const dir = version({ "team/tester.md": card("name: tester\nwhen_to_use: x\ntools: no_write") });
	const e = configError(() => open(dir));
	assert.equal(e.file, join(dir, "team", "tester.md"));
});

test("Q-M4-2 (registry part): scope resolution R-5 to R-8b; an object-valued key reaches the handler intact", () => {
	const rb: RulebookView = {
		name: "x", description: "", limits: { usd_per_trial: null, wall_clock_sec: null }, norms: "",
		forum: { "a.both": "forum", "a.obj": { n: 2, on: true } },
		thread_types: {
			work: { description: "W.", auto_open: false, auto_join: false, "a.both": "work", "a.tt": "work", "a.obj": { n: 5, on: false } },
			general: { description: "G.", auto_open: true, auto_join: true, "a.tt": "general" },
		},
	};
	const ev = (hook: HookName, thread: { id: string; type: string } | null, extra: object = {}, role: "manager" | "member" = "member") =>
		({ hook, seq: 1, at: "", actor: { name: role === "manager" ? "manager" : "m1", role }, thread, task: null, approved: null, ...extra });
	const both = { key: "a.both", scope: ["forum", "thread_type"] as const };
	const tt = { key: "a.tt", scope: ["thread_type"] as const };
	const obj = { key: "a.obj", scope: ["forum", "thread_type"] as const };
	assert.equal(resolveValue(both, ev("thread.post", { id: "T1", type: "work" }), rb), "work", "a thread-type value overrides the forum value");
	assert.equal(resolveValue(both, ev("tool.call", { id: "T1", type: "work" }), rb), "work", "a thread-less hook with the actor's task's thread (R-6)");
	assert.equal(resolveValue(both, ev("tool.call", null, {}, "manager"), rb), "forum", "the manager's tool call uses the forum value");
	assert.equal(resolveValue(both, ev("thread.create", null, { type: "work" }), rb), "work", "thread.create resolves with the requested type");
	assert.equal(resolveValue(tt, ev("member.idle", null), rb), undefined, "a thread-type-only rule is not called with a null thread (R-8a)");
	assert.equal(resolveValue(tt, ev("plan.submit", { id: "T1", type: "work" }), rb), undefined, "R-7");
	assert.deepEqual(resolveValue(obj, ev("trial.end", null), rb), { n: 2, on: true });
	assert.deepEqual(resolveValue(obj, ev("task.close", { id: "T1", type: "work" }), rb), { n: 5, on: false });
});

test("the kernel options are declared like rules: valid declarations whose defaults are base-1's values", () => {
	const base = open(BASE).rulebook;
	for (const o of KERNEL_OPTIONS) {
		assert.equal(specProblem(o.value), null, o.key);
		assert.equal(valueProblem(o.value, o.default), null, o.key);
		for (const v of valuesOfSpec(o.value, o.default)) {
			const sentence = typeof o.describe === "function" ? o.describe(v) : o.describe[String(v)];
			assert.ok(typeof sentence === "string" && sentence.length > 0 && sentence.length <= DESCRIBE_MAX_CHARS, `${o.key}=${String(v)}: ${sentence}`);
		}
		if (o.scope.includes("forum")) assert.deepEqual(base.forum[o.key], o.default, o.key);
		else for (const t of Object.values(base.thread_types)) assert.equal(typeof t[o.key], "boolean", o.key);
	}
	assert.deepEqual(KERNEL_OPTIONS.map((o) => o.key), ["workspace", "team.spawn", "member.idle_turns", "request.timeout_sec", "auto_open", "auto_join"]);
});
