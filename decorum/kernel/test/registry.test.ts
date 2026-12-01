// The rule registry (W1.4): declaration validation (R-9, R-12 to R-14, R-16), version-folder discovery,
// duplicate keys, rulebook reading (both formats) and value checks (R-17 to R-19), scope resolution (R-5 to
// R-8b). Q-M1-7: each registry error is a RuleConfigError that names the file (the CLI exits 2 on it, K-8).
import assert from "node:assert/strict";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import type { HookName, RulebookView, ValueSpec } from "../src/api.ts";
import { DESCRIBE_MAX_CHARS } from "../src/constants.ts";
import {
	RuleConfigError,
	buildRegistry,
	checkRulebookValues,
	checkVersionDir,
	discoverRuleFiles,
	loadRegistry,
	readRulebookView,
	resolveValue,
	rulebookViewFromData,
	valueProblem,
	valuesOfSpec,
	type RegistryEntry,
	type RuleInfo,
} from "../src/registry.ts";
import { loadRuleFile, loadRuleSource } from "../src/sandbox.ts";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = join(HERE, "..", "..", "..");
const TMP = mkdtempSync(join(tmpdir(), "decorum-registry-"));
after(() => rmSync(TMP, { recursive: true, force: true }));

interface Decl {
	key?: string;
	scope?: string;
	enforcement?: string;
	value?: string;
	default?: string;
	describe?: string;
	on?: string;
}
/** A rule source; each field is the source text of that property. */
function ruleSource(d: Decl = {}): string {
	return `import type { RuleFactory } from "../../../kernel/src/api.ts";
const rule: RuleFactory = ({ allow, refuse }) => ({
	key: ${d.key ?? '"probe.rule"'},
	scope: ${d.scope ?? '["forum"]'},
	enforcement: ${d.enforcement ?? '"prevented"'},
	value: ${d.value ?? '{ kind: "enum", values: ["off", "on"] }'},
	default: ${d.default ?? '"off"'},
	describe: ${d.describe ?? '{ off: "Probe: off.", on: "Probe: on." }'},
	on: ${d.on ?? '{ "tool.call": (_e, _s, v) => (v === "on" ? refuse("no") : allow()) }'},
});
export default rule;
`;
}

function loadError(d: Decl, file = "/versions/vX/rules/probe.rule.ts"): RuleConfigError {
	try {
		loadRuleSource(ruleSource(d), file);
	} catch (e) {
		assert.ok(e instanceof RuleConfigError, String(e));
		assert.equal(e.file, file);
		assert.ok(e.message.startsWith(`${file}: `), e.message);
		return e;
	}
	assert.fail(`loaded: ${JSON.stringify(d)}`);
}

test("a valid declaration loads with its validated info", () => {
	const r = loadRuleSource(ruleSource(), "/versions/vX/rules/probe.rule.ts");
	assert.deepEqual(r.info, {
		key: "probe.rule",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "enum", values: ["off", "on"] },
		default: "off",
		describe: { off: "Probe: off.", on: "Probe: on." },
		hooks: ["tool.call"],
	});
});

test("key: equal to the file name (R-9), a valid rule key, not a thread-type field", () => {
	assert.match(loadError({ key: '"other.rule"' }).message, /key "other\.rule" does not match the file name \(expected key "probe\.rule", R-9\)/);
	for (const bad of ['"Probe.Rule"', '"probe..rule"', '"probe rule"', '"1probe"', '".probe"', '"probe-rule"', '""']) {
		const file = `/v/rules/${JSON.parse(bad)}.ts`;
		assert.match(loadError({ key: bad }, file).message, /is not a valid rule key/, bad);
	}
	assert.match(loadError({ key: '"description"' }, "/v/rules/description.ts").message, /reserved for a thread type field/);
	assert.match(loadError({ key: "42" }).message, /`key` must be a string/);
	// Without a file there is no file-name check.
	assert.equal(loadRuleSource(ruleSource({ key: '"any.key"' }), null).info.key, "any.key");
});

test("scope and enforcement (section 2.4, R-13a)", () => {
	for (const bad of ["[]", '["forum", "forum"]', '["thread"]', '"forum"']) assert.match(loadError({ scope: bad }).message, /scope .* must be a non-empty list/, bad);
	assert.match(loadError({ enforcement: '"enforced"' }).message, /enforcement "enforced" must be/);
	assert.deepEqual(loadRuleSource(ruleSource({ scope: '["thread_type", "forum"]' }), null).info.scope, ["thread_type", "forum"]);
});

test("value specs (R-12)", () => {
	const cases: [string, RegExp][] = [
		['{ kind: "enum", values: [] }', /non-empty `values`/],
		['{ kind: "enum", values: ["off", "off"] }', /distinct/],
		['{ kind: "enum", values: ["off", 3] }', /non-empty strings/],
		['{ kind: "int", min: 5, max: 1 }', /`min` is above `max`/],
		['{ kind: "int", min: 0.5, max: null }', /integer or null/],
		['{ kind: "int", min: 0, max: null, nullable: "yes" }', /`nullable` must be a boolean/],
		['{ kind: "object", fields: { a: { kind: "object", fields: { b: { kind: "bool" } } } } }', /cannot be nested/],
		['{ kind: "object", fields: {} }', /non-empty `fields`/],
		['{ kind: "float" }', /unknown value kind "float"/],
		['"off"', /must be an object with a `kind`/],
	];
	for (const [spec, re] of cases) assert.match(loadError({ value: spec, describe: '() => "Probe."' }).message, re, spec);
});

test("default: present and inside the value spec (R-16)", () => {
	assert.match(loadError({ default: '"maybe"' }).message, /default "maybe" is not in the value spec: "maybe" is not one of off, on/);
	assert.match(loadError({ default: "undefined" }).message, /`default` is missing/);
	assert.match(loadError({ value: '{ kind: "int", min: 1, max: 5 }', default: "9", describe: '() => "Probe."' }).message, /9 is above the maximum 5/);
	assert.match(loadError({ value: '{ kind: "int", min: 1, max: 5 }', default: "null", describe: '() => "Probe."' }).message, /null is not allowed/);
	assert.match(loadError({ value: '{ kind: "bool" }', default: '"false"', describe: '() => "Probe."' }).message, /is not true or false/);
});

test("on: only known hook names, each a function (R-14)", () => {
	assert.match(loadError({ on: '{ "tool.cal": () => allow() }' }).message, /on: unknown hook "tool\.cal" \(R-14\)/);
	assert.match(loadError({ on: '{ "tool.call": "allow" }' }).message, /handler for tool\.call is not a function/);
	assert.match(loadError({ on: "undefined" }).message, /`on` must be an object/);
	assert.deepEqual(loadRuleSource(ruleSource({ on: "{}" }), null).info.hooks, []);
});

test("describe: one sentence per value within DESCRIBE_MAX_CHARS (R-13)", () => {
	assert.match(loadError({ describe: '{ off: "Probe: off." }' }).message, /describe: no sentence for value "on" \(R-13\)/);
	assert.match(loadError({ describe: '{ off: "Probe: off.", on: "Probe: on.", maybe: "x" }' }).message, /"maybe" is not a value of the rule/);
	assert.match(loadError({ describe: `{ off: "Probe.", on: "${"x".repeat(DESCRIBE_MAX_CHARS + 1)}" }` }).message, new RegExp(`has ${DESCRIBE_MAX_CHARS + 1} characters, more than ${DESCRIBE_MAX_CHARS}`));
	assert.match(loadError({ value: '{ kind: "int", min: 0, max: 9 }', default: "1", describe: '{ "1": "One." }' }).message, /must be a function of the value for an int value/);
	assert.match(loadError({ value: '{ kind: "int", min: 0, max: 9 }', default: "1", describe: "(v) => (v === 9 ? 42 : `Value ${v}.`)" }).message, /no sentence for value 9/);
	assert.match(loadError({ describe: '(v) => { if (v === "on") throw new Error("nope"); return "Off."; }' }).message, /describe\("on"\) threw: Error: nope/);
	assert.match(loadError({ describe: "undefined" }).message, /`describe` must be an object/);
	const bool = loadRuleSource(ruleSource({ value: '{ kind: "bool" }', default: "false", describe: '{ true: "Yes.", false: "No." }' }), null);
	assert.equal(bool.describe(true), "Yes.");
	const int = loadRuleSource(ruleSource({ value: '{ kind: "int", min: 0, max: null, nullable: true }', default: "3", describe: '(v) => (v === null ? "No cap." : `Cap ${v}.`)' }), null);
	assert.equal(int.describe(null), "No cap.");
	assert.equal(int.describe(7), "Cap 7.");
});

test("valuesOfSpec and valueProblem", () => {
	assert.deepEqual(valuesOfSpec({ kind: "enum", values: ["a", "b"] }, "a"), ["a", "b"]);
	assert.deepEqual(valuesOfSpec({ kind: "bool" }, false), [true, false]);
	assert.deepEqual(valuesOfSpec({ kind: "int", min: 0, max: null, nullable: true }, 6), [0, 6, null]);
	assert.deepEqual(valuesOfSpec({ kind: "int", min: 1, max: 1 }, 1), [1]);
	const obj: ValueSpec = { kind: "object", fields: { n: { kind: "int", min: 1, max: 3 }, on: { kind: "bool" } } };
	assert.deepEqual(valuesOfSpec(obj, { n: 2, on: false }), [{ n: 2, on: false }, { n: 1, on: false }, { n: 3, on: false }, { n: 2, on: true }]);
	assert.equal(valueProblem(obj, { n: 2, on: true }), null);
	assert.equal(valueProblem(obj, { n: 2 }), "missing field on");
	assert.equal(valueProblem(obj, { n: 2, on: true, x: 1 }), "unknown field x");
	assert.equal(valueProblem(obj, { n: 4, on: true }), "field n: 4 is above the maximum 3");
});

// ---------------------------------------------------------------------------------------------------------
// Version folders (Q-M1-7)
// ---------------------------------------------------------------------------------------------------------

/** A section 6.1 rulebook whose forum holds the two probe rules' keys (visibility, budget.max_live_workers). */
const PROBE_RULEBOOK = `name: probe
limits:
  usd_per_trial: 10
  wall_clock_sec: 9000
forum:
  visibility: all
  budget.max_live_workers: 4
thread_types:
  general:
    description: Everyone.
    auto_open: true
    auto_join: true
norms: ""
`;

/** A version folder with PROBE_RULEBOOK and the given rule files (file name -> source). */
function versionDir(name: string, rules: Record<string, string>, rulebook = PROBE_RULEBOOK): string {
	const dir = join(TMP, name);
	mkdirSync(join(dir, "rules"), { recursive: true });
	writeFileSync(join(dir, "rulebook.yaml"), rulebook);
	for (const [file, text] of Object.entries(rules)) writeFileSync(join(dir, "rules", file), text);
	return dir;
}

const visibility = ruleSource({
	key: '"visibility"',
	value: '{ kind: "enum", values: ["all", "participants"] }',
	default: '"all"',
	describe: '{ all: "Read all.", participants: "Read yours." }',
});
const maxLive = ruleSource({
	key: '"budget.max_live_workers"',
	value: '{ kind: "int", min: 0, max: null }',
	default: "4",
	describe: "(v) => `At most ${v}.`",
});

function configError(f: () => unknown): RuleConfigError {
	try {
		f();
	} catch (e) {
		assert.ok(e instanceof RuleConfigError, String(e));
		return e;
	}
	assert.fail("no configuration error");
}

test("discoverRuleFiles: rules/*.ts except *.test.ts, sorted; a missing rules/ is an error naming it", () => {
	const dir = versionDir("discover", { "visibility.ts": visibility, "visibility.test.ts": "x", "budget.max_live_workers.ts": maxLive, "notes.md": "x" });
	assert.deepEqual(discoverRuleFiles(dir), [join(dir, "rules", "budget.max_live_workers.ts"), join(dir, "rules", "visibility.ts")]);
	const e = configError(() => discoverRuleFiles(join(TMP, "nowhere")));
	assert.match(e.message, /nowhere\/rules: the version folder has no rules\/ directory/);
});

test("checkVersionDir: a valid version loads, sorted by key, with its rulebook view", () => {
	const dir = versionDir("ok", { "visibility.ts": visibility, "budget.max_live_workers.ts": maxLive });
	const { registry, rulebook } = checkVersionDir(dir, loadRuleFile);
	assert.deepEqual(registry.rules.map((r) => r.info.key), ["budget.max_live_workers", "visibility"]);
	assert.equal(registry.byKey.get("visibility")!.file, join(dir, "rules", "visibility.ts"));
	assert.equal(rulebook.forum["budget.max_live_workers"], 4);
});

test("Q-M1-7: each registry error names the offending file", () => {
	const cases: [string, Record<string, string>, RegExp][] = [
		["default-outside", { "visibility.ts": ruleSource({ key: '"visibility"', value: '{ kind: "enum", values: ["all", "participants"] }', default: '"some"', describe: '{ all: "A.", participants: "P." }' }) }, /default "some" is not in the value spec/],
		["unknown-hook", { "visibility.ts": ruleSource({ key: '"visibility"', value: '{ kind: "enum", values: ["all", "participants"] }', default: '"all"', describe: '{ all: "A.", participants: "P." }', on: '{ "thread.reed": () => allow() }' }) }, /unknown hook "thread\.reed"/],
		["missing-describe", { "visibility.ts": ruleSource({ key: '"visibility"', value: '{ kind: "enum", values: ["all", "participants"] }', default: '"all"', describe: '{ all: "A." }' }) }, /no sentence for value "participants"/],
		["file-name", { "visibility.ts": maxLive }, /does not match the file name/],
		["export-not-last", { "visibility.ts": visibility + "const after = 1;\n" }, /must be the file's last statement/],
		["value-import", { "visibility.ts": 'import { readFileSync } from "node:fs";\n' + visibility }, /value import/],
	];
	for (const [name, rules, re] of cases) {
		const dir = versionDir(`q-m1-7-${name}`, rules);
		const e = configError(() => checkVersionDir(dir, loadRuleFile));
		const file = join(dir, "rules", "visibility.ts");
		assert.equal(e.file, file, name);
		assert.ok(e.message.startsWith(`${file}: `), `${name}: ${e.message}`);
		assert.match(e.message, re, name);
	}
});

test("Q-M1-7: a duplicate key names both files (R-16)", () => {
	const info = (key: string): RuleInfo => ({ key, scope: ["forum"], enforcement: "prevented", value: { kind: "bool" }, default: false, describe: null, hooks: [] });
	const e = configError(() => buildRegistry([{ file: "/v/rules/a.ts", info: info("a") }, { file: "/v/rules/b.ts", info: info("a") }]));
	assert.equal(e.message, '/v/rules/b.ts: duplicate rule key "a", also declared by /v/rules/a.ts (R-16)');
	assert.equal(e.file, "/v/rules/b.ts");
	// Through a version folder, with a loader whose key does not come from the file name.
	const dir = versionDir("duplicate", { "x.ts": "", "y.ts": "" });
	const e2 = configError(() => loadRegistry(dir, (file) => ({ file, info: info("same") })));
	assert.ok(e2.message.startsWith(join(dir, "rules", "y.ts")), e2.message);
});

test("rulebook values: completeness (R-18), values in the spec (R-17), no forum-only key under a thread type (R-19)", () => {
	const v = loadRuleSource(visibility, null);
	const tt = loadRuleSource(ruleSource({ key: '"thread.notify"', scope: '["thread_type"]' }), null);
	const both = loadRuleSource(ruleSource({ key: '"thread.read"', scope: '["forum", "thread_type"]' }), null);
	const rules: RegistryEntry[] = [v, tt, both];
	const view = (forum: RulebookView["forum"], thread_types: RulebookView["thread_types"] = {}): RulebookView => ({
		name: "x", description: "", limits: { usd_per_trial: null, wall_clock_sec: null }, forum, thread_types, norms: "",
	});
	const type = (values: Record<string, string>) => ({ description: "T.", auto_open: false, auto_join: false, ...values });
	const ok = view({ visibility: "all", "thread.read": "off", workspace: "shared" }, { work: type({ "thread.notify": "on" }) });
	checkRulebookValues(rules, ok, "rb.yaml");
	assert.equal(configError(() => checkRulebookValues(rules, view({ "thread.read": "off" }), "rb.yaml")).message, "rb.yaml: forum.visibility: missing (every forum-scoped key must be set, R-18)");
	assert.match(configError(() => checkRulebookValues(rules, view({ visibility: "some", "thread.read": "off" }), "rb.yaml")).message, /^rb\.yaml: forum\.visibility: "some" is not one of all, participants \(R-17\)$/);
	assert.match(configError(() => checkRulebookValues(rules, view({ visibility: "all", "thread.read": "off" }, { work: type({}) }), "rb.yaml")).message, /thread_types\.work\.thread\.notify: missing \(R-18\)/);
	assert.match(configError(() => checkRulebookValues(rules, view({ visibility: "all", "thread.read": "off" }, { work: type({ "thread.notify": "on", visibility: "all" }) }), "rb.yaml")).message, /forum-only key cannot be set under a thread type \(R-19\)/);
	assert.match(configError(() => checkRulebookValues(rules, view({ visibility: "all", "thread.read": "off" }, { work: type({ "thread.notify": "loud" }) }), "rb.yaml")).message, /thread_types\.work\.thread\.notify: "loud" is not one of off, on/);
	// With the kernel options given, their values are checked and an unknown key is refused.
	const options = { workspace: { kind: "enum", values: ["shared", "isolated"] } as ValueSpec };
	checkRulebookValues(rules, ok, "rb.yaml", options);
	assert.match(configError(() => checkRulebookValues(rules, view({ ...ok.forum, workspace: "own" }, ok.thread_types), "rb.yaml", options)).message, /forum\.workspace: "own" is not one of shared, isolated/);
	assert.match(configError(() => checkRulebookValues(rules, view({ ...ok.forum, posting: "all" }, ok.thread_types), "rb.yaml", options)).message, /forum\.posting: unknown key: neither a rule of this version nor a kernel option \(R-17\)/);
});

test("checkVersionDir: a rulebook value outside a rule's spec names rulebook.yaml", () => {
	const dir = versionDir("bad-value", { "visibility.ts": visibility }, PROBE_RULEBOOK.replace("visibility: all", "visibility: some"));
	const e = configError(() => checkVersionDir(dir, loadRuleFile));
	assert.equal(e.file, join(dir, "rulebook.yaml"));
	assert.match(e.message, /forum\.visibility: "some" is not one of all, participants/);
});

test("rulebookViewFromData: the phase 1 format (v900-fixture); the legacy base-0 format is refused (W4.2)", () => {
	const v900 = readRulebookView(join(REPO, "decorum", "evolver", "contracts", "fixtures", "v900-fixture", "rulebook.yaml"));
	assert.equal(v900.forum["task.verify"], "test_run");
	assert.deepEqual(Object.keys(v900.thread_types), ["general", "work"]);
	assert.equal(v900.thread_types.general!["thread.notify"], "mentions");
	// The forum path refuses the base-0 format; readRulebookView (the rule-test harness) still reads it until v000-base0 goes.
	const base0 = join(REPO, "decorum", "versions", "v000-base0");
	assert.match(configError(() => checkVersionDir(base0, loadRuleFile)).message, /unknown top-level section "visibility" \(R-17\)/);
	assert.deepEqual(readRulebookView(join(base0, "rulebook.yaml")).thread_types, {});
	const bad = (raw: unknown) => configError(() => rulebookViewFromData(raw, "rb.yaml")).message;
	const ok = { name: "x", limits: { usd_per_trial: 1, wall_clock_sec: null }, forum: {}, thread_types: { work: { description: "W.", auto_open: false, auto_join: false } }, norms: "" };
	rulebookViewFromData(ok, "rb.yaml");
	assert.match(bad([]), /must be a YAML mapping/);
	assert.match(bad({ ...ok, name: "" }), /name: must be a non-empty string/);
	assert.match(bad({ ...ok, extra: 1 }), /unknown top-level section "extra"/);
	assert.match(bad({ ...ok, limits: { usd: 1, usd_per_trial: 1, wall_clock_sec: 1 } }), /limits\.usd: unknown limit/);
	assert.match(bad({ ...ok, limits: { usd_per_trial: -1, wall_clock_sec: 1 } }), /limits\.usd_per_trial: -1 is not a number > 0 or null/);
	assert.match(bad({ ...ok, forum: { visibility: ["all"] } }), /forum\.visibility: \["all"\] is not a value/);
	assert.match(configError(() => readRulebookView(join(TMP, "none.yaml"))).message, /cannot read the rulebook/);
});

test("resolveValue: R-5 to R-8b", () => {
	const rb: RulebookView = {
		name: "x", description: "", limits: { usd_per_trial: null, wall_clock_sec: null }, norms: "",
		forum: { "a.both": "forum", "a.forum": "forum" },
		thread_types: { work: { description: "W.", auto_open: false, auto_join: false, "a.both": "work", "a.tt": "work" }, general: { description: "G.", auto_open: true, auto_join: true, "a.tt": "general" } },
	};
	const ev = (hook: HookName, thread: { id: string; type: string } | null, extra: object = {}) => ({ hook, seq: 1, at: "", actor: { name: "m1", role: "member" as const }, thread, task: null, approved: null, ...extra });
	const both = { key: "a.both", scope: ["forum", "thread_type"] as const };
	const forum = { key: "a.forum", scope: ["forum"] as const };
	const tt = { key: "a.tt", scope: ["thread_type"] as const };
	assert.equal(resolveValue(both, ev("thread.post", { id: "T1", type: "work" }), rb), "work"); // R-5
	assert.equal(resolveValue(both, ev("thread.post", { id: "T2", type: "general" }), rb), "forum"); // R-5 fallback
	assert.equal(resolveValue(both, ev("thread.create", null, { type: "work" }), rb), "work"); // R-5: requested type
	assert.equal(resolveValue(both, ev("tool.call", null), rb), "forum"); // R-6 with no thread
	assert.equal(resolveValue(both, ev("trial.end", { id: "T1", type: "work" }), rb), "forum"); // R-7
	assert.equal(resolveValue(forum, ev("thread.post", { id: "T1", type: "work" }), rb), "forum");
	assert.equal(resolveValue(tt, ev("thread.post", null), rb), undefined); // R-8a
	assert.equal(resolveValue(tt, ev("trial.end", null), rb), undefined);
	assert.equal(resolveValue(tt, ev("thread.read", { id: "T2", type: "general" }), rb), "general");
});
