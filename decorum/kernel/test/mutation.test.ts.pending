// Mutation test successor (Q-M4-15, Q-M1-8): the kernel owns no rule logic, so replacing any one rule of v000-base
// (base-1, 19 rules) with allow-only handlers must make its paired runtime-level behaviour test fail. For each rule
// file: copy the version folder to a temporary directory, replace every handler of that rule with
// `() => ({ effect: "allow" })`, check the mutant still loads through the rule sandbox and allows, then run only that
// rule's paired tests (test/rules-behaviour.test.ts, names `rules behaviour: <key>` and `rules behaviour: <key>
// (<variant>)`) in a child `node --test` with DECORUM_TEST_VERSION_DIR pointing at the copy, and assert one fails. A
// baseline run of every paired test against an unmutated copy must pass first.
//
// PENDING until the integrated M4 build: the paired tests are test/rules-behaviour.test.ts.pending. The integrator
// replaces the legacy mutation.test.ts (v000-base0) with this file. Cost: one child per rule plus one baseline.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import ts from "typescript";
import { assertAllows, assertNoErrors, callHandler, loadRuleFile, makeEvent, makeState } from "../src/testing.ts";
import type { HookName } from "../src/api.ts";
import { TEST_VERSION_DIR_ENV } from "./helpers.ts";
import { KERNEL_DIR } from "./lint-lib.ts";

/** The test-only variable through which helpers.ts runTrial runs another version folder. */
const VERSION_DIR_ENV = TEST_VERSION_DIR_ENV;
const VERSION_DIR = join(KERNEL_DIR, "..", "versions", "v000-base");
const BEHAVIOUR_FILES = ["test/rules-behaviour.test.ts"];
/** A runaway trial (a mutant can make a scripted authority loop) counts as a failure, not a hang. */
const CHILD_TEST_TIMEOUT_MS = 120_000;

/** The 19 base rules (BR-1 to BR-19); each has `rules behaviour: <key>` tests in test/rules-behaviour.test.ts. */
const RULES = [
	"manager.edits", "member.idle", "plan.amend", "role.tools", "task.assign", "task.close", "task.files", "task.start", "team.max",
	"team.max_live", "team.min", "thread.create", "thread.join", "thread.max_members", "thread.notify", "thread.post", "thread.read",
	"thread.tools", "trial.end",
];
const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** A rule's paired tests: `rules behaviour: <key>`, with an optional ` (<variant>)`. */
const pairedPattern = (key: string) => `^rules behaviour: ${escapeRe(key)}( \\(.*\\))?$`;
const isPaired = (key: string, name: string) => new RegExp(pairedPattern(key)).test(name);

const ruleKeys = () =>
	readdirSync(join(VERSION_DIR, "rules"))
		.filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts"))
		.map((f) => f.slice(0, -3))
		.sort();

const scratch = mkdtempSync(join(tmpdir(), "decorum-mutation-"));
after(() => rmSync(scratch, { recursive: true, force: true }));
let nCopies = 0;
function copyVersion(): string {
	const dir = join(scratch, `v${++nCopies}`, "v000-base");
	cpSync(VERSION_DIR, dir, { recursive: true });
	return dir;
}

/** The rule's source with every handler under `on:` replaced by an allow-only one; also the hooks replaced. */
export function allowOnly(source: string): { text: string; hooks: string[] } {
	const sf = ts.createSourceFile("rule.ts", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
	const edits: Array<{ start: number; end: number; text: string }> = [];
	const hooks: string[] = [];
	const visit = (node: ts.Node) => {
		if (ts.isPropertyAssignment(node) && ts.isIdentifier(node.name) && node.name.text === "on" && ts.isObjectLiteralExpression(node.initializer)) {
			for (const p of node.initializer.properties) {
				if (!(ts.isPropertyAssignment(p) || ts.isMethodDeclaration(p)) || !p.name || !(ts.isStringLiteral(p.name) || ts.isIdentifier(p.name)))
					throw new Error(`unexpected member of on: ${p.getText(sf)}`);
				hooks.push(p.name.text);
				edits.push({ start: p.getStart(sf), end: p.getEnd(), text: `${JSON.stringify(p.name.text)}: () => ({ effect: "allow" })` });
			}
			return;
		}
		ts.forEachChild(node, visit);
	};
	visit(sf);
	let text = source;
	for (const e of edits.sort((a, b) => b.start - a.start)) text = text.slice(0, e.start) + e.text + text.slice(e.end);
	return { text, hooks };
}


/** The child's environment: VERSION_DIR_ENV set, and without the parent runner's NODE_TEST_CONTEXT (with it, the
 * child believes it is a subprocess of this runner and skips running files). */
function childEnv(versionDir: string): NodeJS.ProcessEnv {
	const env: NodeJS.ProcessEnv = { ...process.env, [VERSION_DIR_ENV]: versionDir };
	delete env.NODE_TEST_CONTEXT;
	return env;
}

/**
 * Runs the paired tests of `keys` in a child with VERSION_DIR_ENV set. Counts the child's top-level results by name:
 * `ran` and `pass` among the paired tests; `fail` over every entry, so a crashed file counts as a failure.
 */
function runPaired(versionDir: string, keys: readonly string[]): { ran: number; pass: number; fail: number; out: string } {
	const r = spawnSync(
		process.execPath,
		[
			"--import",
			"./test/isolate-git.ts",
			"--test",
			"--test-reporter=tap",
			"--test-concurrency=1",
			`--test-timeout=${CHILD_TEST_TIMEOUT_MS}`,
			...keys.map((k) => `--test-name-pattern=${pairedPattern(k)}`),
			...BEHAVIOUR_FILES,
		],
		{ cwd: KERNEL_DIR, env: childEnv(versionDir), encoding: "utf8", maxBuffer: 64 * 1024 * 1024 },
	);
	const results = [...r.stdout.matchAll(/^(ok|not ok) \d+ - (.*)$/gm)].map((m) => ({ ok: m[1] === "ok", name: m[2]! }));
	const named = results.filter((x) => keys.some((k) => isPaired(k, x.name)));
	return {
		ran: named.length,
		pass: named.filter((x) => x.ok).length,
		fail: results.filter((x) => !x.ok).length + (r.status !== 0 && results.every((x) => x.ok) ? 1 : 0),
		out: `${r.stdout}\n${r.stderr}`,
	};
}

test("mutation: every rule file of v000-base has paired behaviour tests", () => {
	assert.deepEqual(ruleKeys(), [...RULES].sort());
	const source = readFileSync(join(KERNEL_DIR, BEHAVIOUR_FILES[0]!), "utf8");
	for (const key of RULES) assert.ok(source.includes(`"rules behaviour: ${key}"`), `no test named "rules behaviour: ${key}"`);
});

test("mutation: the paired tests pass against an unmutated copy of the version folder (baseline)", () => {
	const r = runPaired(copyVersion(), RULES);
	assert.ok(r.ran >= RULES.length, `every paired test was selected and ran\n${r.out.slice(-4000)}`);
	assert.equal(r.fail, 0, r.out.slice(-4000));
	assert.equal(r.pass, r.ran);
});

for (const key of RULES) {
	test(`mutation: ${key} with allow-only handlers fails its paired behaviour tests`, () => {
		const dir = copyVersion();
		const file = join(dir, "rules", `${key}.ts`);
		const { text, hooks } = allowOnly(readFileSync(file, "utf8"));
		assert.ok(hooks.length > 0, `${key}.ts has no handlers to replace`);
		writeFileSync(file, text);
		// the mutant is a valid rule that allows everything, so a failure below is the missing logic, not a load error
		const mutant = loadRuleFile(file);
		assert.equal(mutant.key, key);
		for (const hook of hooks) {
			const outcome = callHandler(mutant, hook as HookName, makeEvent(hook as HookName), makeState(), mutant.default);
			assertAllows(outcome);
			assertNoErrors(outcome);
		}
		const r = runPaired(dir, [key]);
		assert.ok(r.ran >= 1, `the paired tests were selected and ran\n${r.out.slice(-4000)}`);
		assert.ok(r.fail >= 1, `no paired test of ${key} failed with its handlers replaced by allow-only: the kernel still enforces it\n${r.out.slice(-2000)}`);
	});
}
