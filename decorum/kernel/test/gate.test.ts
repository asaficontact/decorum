// The kernel's half of the check gate (src/gate.ts; W6.3; P1 06 Q-M6-2, Q-M6-4, section 7): step 4's rule source checks
// through the sandbox loader, step 8's default check over the corpus, step 9's folder B and normalised comparison,
// step 10's reading of a smoke trial folder. Gate runs end to end are in decorum/evolver/tests (pytest).
//
// None of these runs a trial: they hold before forum v2. The equivalence runs themselves need forum v2 and are covered
// by the gate harness.

import assert from "node:assert/strict";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { classifyLoadError, defaultCheckFindings, equivalence, equivalenceFolderB, ruleSourceFindings, smokeTraceFindings } from "../src/gate.ts";
import { firstDifference, normaliseTrace } from "../src/gate_scenarios.ts";
import { loadRule } from "../src/hooks.ts";
import { readYamlFile } from "../src/registry.ts";
import { BASE_VERSION, CORPUS_FILE } from "./golden/corpus.ts";

const scratch = mkdtempSync(join(tmpdir(), "decorum-gate-test-"));
after(() => rmSync(scratch, { recursive: true, force: true }));
let n = 0;

/** A copy of v000-base with extra rule files (name -> source) and forum values added to its rulebook. */
function version(files: { readonly [name: string]: string }, forum: { readonly [key: string]: string } = {}, drop: readonly string[] = []): string {
	const dir = join(scratch, `v${++n}`, "v999-test");
	cpSync(BASE_VERSION, dir, { recursive: true });
	for (const f of drop) rmSync(join(dir, "rules", f));
	for (const [name, text] of Object.entries(files)) writeFileSync(join(dir, "rules", name), text);
	const file = join(dir, "rulebook.yaml");
	const lines = readFileSync(file, "utf8").split("\n");
	const at = lines.findIndex((l) => /^forum:\s*$/.test(l));
	lines.splice(at + 1, 0, ...Object.entries(forum).map(([k, v]) => `  ${k}: ${v}`));
	writeFileSync(file, lines.join("\n"));
	return dir;
}

/** A rule source: `body` is the text of the `on` object; `top` comes before the factory. */
function ruleText(key: string, body: string, o: { top?: string; scope?: string; dflt?: string; tail?: string; imports?: string } = {}): string {
	return `${o.imports ?? 'import type { RuleFactory } from "../../../kernel/src/api.ts";'}
${o.top ?? ""}
const rule: RuleFactory = ({ allow, refuse, notify }) => ({
  key: ${JSON.stringify(key)},
  scope: ${o.scope ?? '["forum"]'},
  enforcement: "prevented",
  value: { kind: "enum", values: ["off", "on"] },
  default: ${o.dflt ?? '"off"'},
  describe: { off: "Off.", on: "On." },
  on: ${body},
});
export default rule;
${o.tail ?? ""}`;
}

// ---- step 4 ----

test("step 4: the loader's refusals are classified as section 7 says, one finding per file, naming the identifier", () => {
	const quiet = `{ "tool.call": () => allow() }`;
	const forbidden: { [ident: string]: string } = {
		Date: `{ "tool.call": () => (Date.now() > 0 ? allow() : allow()) }`,
		"Math.random": `{ "tool.call": () => (Math.random() > 2 ? refuse("x") : allow()) }`,
		process: `{ "tool.call": () => (process.env.X ? refuse("x") : allow()) }`,
		require: `{ "tool.call": () => { require("fs"); return allow(); } }`,
		fetch: `{ "tool.call": () => { fetch("http://x"); return allow(); } }`,
		eval: `{ "tool.call": () => { eval("1"); return allow(); } }`,
		Function: `{ "tool.call": () => { Function("return 1")(); return allow(); } }`,
		setTimeout: `{ "tool.call": () => { setTimeout(() => 0, 1); return allow(); } }`,
		"import()": `{ "tool.call": () => { import("node:fs"); return allow(); } }`,
	};
	const files: { [name: string]: string } = {
		"zz.name.ts": ruleText("zz.other", quiet),
		"zz.imp.ts": ruleText("zz.imp", quiet, { imports: 'import { HOOKS } from "../../../kernel/src/api.ts";\nimport type { RuleFactory } from "../../../kernel/src/api.ts";' }),
		"zz.exp.ts": ruleText("zz.exp", quiet, { tail: "const later = 1;\n" }),
		"zz.enum.ts": ruleText("zz.enum", quiet, { top: "enum Mode { A, B }" }),
		"zz.decl.ts": ruleText("zz.decl", quiet).replace('enforcement: "prevented"', 'enforcement: "sometimes"'),
		"zz.fine.ts": ruleText("zz.fine", quiet),
	};
	Object.entries(forbidden).forEach(([, body], i) => (files[`zz.f${i}.ts`] = ruleText(`zz.f${i}`, body)));
	const dir = version(files);
	const byFile = new Map(ruleSourceFindings(dir).map((f) => [f.file, f]));
	assert.equal(byFile.get("rules/zz.name.ts")?.code, "file_name");
	assert.equal(byFile.get("rules/zz.imp.ts")?.code, "import");
	assert.equal(byFile.get("rules/zz.exp.ts")?.code, "export");
	assert.equal(byFile.get("rules/zz.enum.ts")?.code, "syntax");
	Object.keys(forbidden).forEach((ident, i) => {
		const f = byFile.get(`rules/zz.f${i}.ts`);
		assert.equal(f?.code, "forbidden_identifier", ident);
		assert.ok(f!.message.includes(`forbidden identifier '${ident}'`), `${ident}: ${f!.message}`);
		assert.equal(f!.key, `zz.f${i}`);
	});
	assert.ok(!byFile.has("rules/zz.decl.ts"), "a declaration problem is step 6's");
	assert.ok(!byFile.has("rules/zz.fine.ts"));
	assert.equal(byFile.size, 4 + Object.keys(forbidden).length, "v000-base's own rules load");
});

test("classifyLoadError: line numbers are read; an unknown problem is left to step 6", () => {
	assert.deepEqual(classifyLoadError("line 3: `Date` is not allowed in a rule file: a rule uses only deterministic ECMAScript built-ins (R-10)"), {
		code: "forbidden_identifier",
		what: "forbidden identifier 'Date' (R-10)",
		line: 3,
	});
	assert.equal(classifyLoadError("describe: no sentence for value \"x\" (R-13)"), null);
});

// ---- step 8 ----

test("step 8 (Q-M6-4): an added rule that refuses under its default fails, naming key and hook; a no-op default and built-in rules pass", () => {
	const dir = version(
		{
			"zz.loud.ts": ruleText("zz.loud", `{ "tool.call": (e, s, v) => (v === "off" && e.tool === "bash" ? refuse("no bash") : allow()), "task.close": () => allow() }`),
			"zz.quiet.ts": ruleText("zz.quiet", `{ "tool.call": (e, s, v) => (v === "on" ? refuse("no") : allow()), "thread.post": (e, s, v) => (v === "on" ? notify([s.manager], "x") : allow()) }`),
			"zz.typed.ts": ruleText("zz.typed", `{ "trial.start": () => refuse("never called: no thread type"), "thread.post": () => allow() }`, { scope: '["thread_type"]' }),
		},
		{ "zz.loud": "off", "zz.quiet": "off" },
	);
	const { findings, checked } = defaultCheckFindings(dir, BASE_VERSION, CORPUS_FILE);
	assert.deepEqual(
		findings.map((f) => [f.code, f.key, f.file]),
		[["default_not_noop", "zz.loud", "rules/zz.loud.ts"]],
	);
	assert.match(findings[0]!.message, /at tool\.call: returned refuse/);
	assert.ok(checked["zz.quiet"]! > 0 && checked["zz.loud"]! > 0);
	assert.ok(!("task.close" in checked), "built-in keys are skipped");
	assert.ok(checked["zz.typed"]! > 0, "a thread_type-only rule is checked on events with a thread (R-8a) only");
});

test("step 8: a handler that throws or loops under its default is not a no-op", () => {
	const dir = version({
		"zz.throws.ts": ruleText("zz.throws", `{ "usage.update": () => { throw new Error("boom"); } }`),
		"zz.loops.ts": ruleText("zz.loops", `{ "clock.tick": () => { for (;;) {} } }`),
	});
	const { findings } = defaultCheckFindings(dir, BASE_VERSION, CORPUS_FILE);
	assert.deepEqual(findings.map((f) => [f.key, /threw: (Error: )?boom/.test(f.message) ? "threw" : /timeout/.test(f.message) ? "timeout" : f.message]), [
		["zz.loops", "timeout"],
		["zz.throws", "threw"],
	]);
});

test("step 8: a missing corpus is a finding", () => {
	assert.deepEqual(defaultCheckFindings(BASE_VERSION, BASE_VERSION, join(scratch, "none.jsonl")).findings.map((f) => f.code), ["corpus_missing"]);
});

// ---- step 9 ----

test("step 9 folder B (E-6a): the parent with this version's rules, each added key at its default, each removed key dropped", () => {
	const mine = version({ "zz.forum.ts": ruleText("zz.forum", `{ "tool.call": () => allow() }`, { dflt: '"on"' }), "zz.typed.ts": ruleText("zz.typed", `{ "thread.post": () => allow() }`, { scope: '["thread_type"]' }) }, {}, ["thread.post.ts"]);
	const added = ["zz.forum.ts", "zz.typed.ts"].map((f) => loadRule(join(mine, "rules", f)).info);
	const b = equivalenceFolderB(BASE_VERSION, mine, join(scratch, "B"), added, ["thread.post"]);
	const rb = readYamlFile(join(b, "rulebook.yaml")) as { forum: Record<string, unknown>; thread_types: Record<string, Record<string, unknown>> };
	assert.equal(rb.forum["zz.forum"], "on");
	assert.ok(!("thread.post" in rb.forum));
	for (const t of Object.values(rb.thread_types)) assert.equal(t["zz.typed"], "off");
	assert.ok(!("zz.typed" in rb.forum));
	assert.deepEqual(readFileSync(join(b, "rules", "zz.forum.ts"), "utf8"), readFileSync(join(mine, "rules", "zz.forum.ts"), "utf8"));
	assert.equal(readFileSync(join(b, "playbook", "manager.md"), "utf8"), readFileSync(join(BASE_VERSION, "playbook", "manager.md"), "utf8"));
});

test("step 9: removing a built-in rule is `skip`, code rule_removed, and runs no trial", async () => {
	const dir = version({}, {}, ["task.files.ts", "task.files.test.ts"]);
	const file = join(dir, "rulebook.yaml");
	writeFileSync(file, readFileSync(file, "utf8").replace(/^ {2}task\.files:.*\n/m, ""));
	const r = await equivalence(dir, BASE_VERSION, BASE_VERSION);
	assert.equal(r.status, "skip");
	assert.equal(r.code, "rule_removed");
	assert.match(r.message, /task\.files is a built-in rule/);
});

test("step 9 normalisation: times, seqs, tool-call ids, scratch paths and arrival-order ids are dropped; added keys leave trial_started", () => {
	const ev = (o: object) => JSON.stringify(o);
	const a = [
		ev({ seq: 1, at: "2026-12-01T00:00:00.000Z", kind: "trial_started", version: { name: "a", sha256: "x" }, kernel: {}, rulebook: { forum: { "task.close": "self" }, thread_types: { work: {} } } }),
		ev({ seq: 2, at: "2026-12-01T00:00:01.000Z", kind: "member_spawned", member: "m1", cwd: "/tmp/repoA", spawned_by: "tool:123:abc" }),
		ev({ seq: 3, at: "2026-12-01T00:00:02.000Z", kind: "post", post: { id: "P2", thread: "T2" } }),
	].join("\n");
	const b = [
		ev({ seq: 1, at: "2026-12-02T00:00:00.000Z", kind: "trial_started", version: { name: "b", sha256: "y" }, kernel: {}, rulebook: { forum: { "task.close": "self", "zz.new": "off" }, thread_types: { work: { "zz.new": "off" } } } }),
		ev({ seq: 3, at: "2026-12-02T00:00:05.000Z", kind: "post", post: { id: "P1", thread: "T2" } }),
		ev({ seq: 2, at: "2026-12-02T00:00:01.000Z", kind: "member_spawned", member: "m1", cwd: "/tmp/repoB", spawned_by: "tool:999:zzz" }),
	].join("\n");
	const na = normaliseTrace(a, { roots: { repo: "/tmp/repoA" } });
	const nb = normaliseTrace(b, { roots: { repo: "/tmp/repoB" }, dropKeys: ["zz.new"] });
	assert.equal(firstDifference(na, nb), null, "same events, other order");
	const extra = normaliseTrace(`${b}\n${ev({ seq: 4, at: "2026-12-02T00:00:06.000Z", kind: "decision", rule: "zz.new", effect: "refuse" })}`, { roots: { repo: "/tmp/repoB" }, dropKeys: ["zz.new"] });
	const d = firstDifference(na, extra);
	assert.equal(d?.side, "B");
	assert.match(d!.event, /"rule":"zz\.new"/);
});

// ---- step 10 ----

function trialFolder(summary: object | null, events: object[] = []): string {
	const dir = join(scratch, `out${++n}`);
	mkdirSync(dir, { recursive: true });
	if (summary !== null) writeFileSync(join(dir, "summary.json"), JSON.stringify(summary));
	writeFileSync(join(dir, "forum.jsonl"), events.map((e) => JSON.stringify(e)).join("\n") + "\n");
	return dir;
}

test("step 10: a pre-v2 summary says the forum is not v2; a missing summary is reported", () => {
	assert.deepEqual(smokeTraceFindings(trialFolder({ decorum_version: "0.1.0", mode: "forum" })).map((f) => f.code), ["forum_not_v2"]);
	assert.deepEqual(smokeTraceFindings(trialFolder(null)).map((f) => f.code), ["smoke_no_summary"]);
});

test("step 10 (section 7): the wall clock, each rule error (key, code timeout) and dropped notifications are findings", () => {
	const out = trialFolder({ schema_version: 2, valid: false, validity: "rule_invalid", rule_errors: 2, notifications_dropped: 3, end_reason: "limits.wall_clock_sec" }, [
		{ seq: 1, kind: "rule_error", rule: "zz.throws", hook: "tool.call", code: "threw", message: "boom" },
		{ seq: 2, kind: "rule_error", rule: "zz.loops", hook: "tool.call", code: "timeout", message: "ran longer than 50 ms" },
		{ seq: 3, kind: "notification", rule: "zz.chatty", dropped: true, recipients: ["manager"] },
	]);
	const f = smokeTraceFindings(out).filter((x) => x.code !== "trace_invalid");
	assert.deepEqual(
		f.map((x) => [x.code, x.key ?? null]),
		[
			["smoke_no_end", null],
			["rule_error", "zz.throws"],
			["rule_error", "zz.loops"],
			["notifications_dropped", "zz.chatty"],
		],
	);
	assert.match(f[2]!.message, /code timeout/);
});
