// Mutation test (phase 1 W1.9, Q-M1-8): the kernel owns no rule logic, so replacing any one rule of v000-base0
// with allow-only handlers must make its paired runtime-level behaviour test fail. For each rule file: copy the
// version folder to a temporary directory, replace every handler of that rule with `() => ({ effect: "allow" })`,
// check the mutant still loads through the rule sandbox and allows, then run only the paired tests in a child
// `node --test --test-name-pattern=...` with VERSION_DIR_ENV pointing at the copy, and assert they fail. A baseline
// run of the same tests against an unmutated copy must pass, so a failure is the mutation's and not the copy's.
//
// Needs task E's wiring (rules loaded from the version folder, with VERSION_DIR_ENV read where the fixed path
// `join(KERNEL_ROOT, "..", "versions", "v000-base0")` resolves; 05-implementation-plan.md risk 4). Committed as
// `.pending` until E lands: rename to mutation.test.ts, and change VERSION_DIR_ENV if E named the variable
// differently. Cost: one child per rule plus one baseline, run one after another, only the paired tests.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import ts from "typescript";
import { assertAllows, assertNoErrors, callHandler, loadRuleFile, makeEvent, makeState } from "../src/testing.ts";
import type { HookName } from "../src/api.ts";
import { KERNEL_DIR } from "./lint-lib.ts";

/** The environment variable through which the kernel loads rules from another version folder (task E, W1.7). */
const VERSION_DIR_ENV = "DECORUM_VERSION_DIR";
const VERSION_DIR = join(KERNEL_DIR, "..", "versions", "v000-base0");
const BEHAVIOUR_FILES = ["test/runtime.test.ts", "test/rules-behaviour.test.ts"];
/** A runaway trial (a mutant can make a scripted authority loop) counts as a failure, not a hang. */
const CHILD_TEST_TIMEOUT_MS = 120_000;

/** Each rule's paired behaviour tests, by exact name (test/rules-behaviour.test.ts lists the coverage). */
const PAIRED: { readonly [key: string]: readonly string[] } = {
	authority: ["under authority: manager the authority's write and edit are refused, and a worker makes the change"],
	"budget.max_live_workers": [
		"assigning past max_live_workers is refused, logged, and shown to the authority",
		"two assign_workers calls in one message respect the live cap and never reuse a name",
		"rules behaviour: under the live cap a finished worker with a new post resumes only when a slot frees",
	],
	"budget.max_workers_total": ["base-0 starts at most 6 workers in a trial"],
	"budget.min_workers_total": [
		"base-0's minimum team: an authority that tries to finish with fewer than 3 workers is sent back with the reason",
		"an authority that never builds the team is stopped by the wake limit, not looped forever",
	],
	closing: ["closing: evidence refuses a finish without evidence"],
	posting: ["rules behaviour: posting: participants refuses a non-participant's post with today's text, and a participant's post goes through"],
	visibility: ["visibility: participants keeps a worker out of other threads"],
};

const ruleKeys = () =>
	readdirSync(join(VERSION_DIR, "rules"))
		.filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts"))
		.map((f) => f.slice(0, -3))
		.sort();

const scratch = mkdtempSync(join(tmpdir(), "decorum-mutation-"));
after(() => rmSync(scratch, { recursive: true, force: true }));
let nCopies = 0;
function copyVersion(): string {
	const dir = join(scratch, `v${++nCopies}`, "v000-base0");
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

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The child's environment: VERSION_DIR_ENV set, and without the parent runner's NODE_TEST_CONTEXT (with it, the
 * child believes it is a subprocess of this runner and skips running files). */
function childEnv(versionDir: string): NodeJS.ProcessEnv {
	const env: NodeJS.ProcessEnv = { ...process.env, [VERSION_DIR_ENV]: versionDir };
	delete env.NODE_TEST_CONTEXT;
	return env;
}

/**
 * Runs the named tests of BEHAVIOUR_FILES in a child with VERSION_DIR_ENV set. Counts the child's top-level results
 * by name (a file with no selected test is reported as a passing entry of its own, so the totals would overcount):
 * `ran` and `pass` among the named tests; `fail` over every entry, so a crashed file counts as a failure.
 */
function runPaired(versionDir: string, names: readonly string[]): { ran: number; pass: number; fail: number; out: string } {
	const r = spawnSync(
		process.execPath,
		[
			"--import",
			"./test/isolate-git.ts",
			"--test",
			"--test-reporter=tap",
			"--test-concurrency=1",
			`--test-timeout=${CHILD_TEST_TIMEOUT_MS}`,
			...names.map((n) => `--test-name-pattern=^${escape(n)}$`),
			...BEHAVIOUR_FILES,
		],
		{ cwd: KERNEL_DIR, env: childEnv(versionDir), encoding: "utf8", maxBuffer: 64 * 1024 * 1024 },
	);
	const results = [...r.stdout.matchAll(/^(ok|not ok) \d+ - (.*)$/gm)].map((m) => ({ ok: m[1] === "ok", name: m[2]! }));
	const named = results.filter((x) => names.includes(x.name));
	return {
		ran: named.length,
		pass: named.filter((x) => x.ok).length,
		fail: results.filter((x) => !x.ok).length + (r.status !== 0 && results.every((x) => x.ok) ? 1 : 0),
		out: `${r.stdout}\n${r.stderr}`,
	};
}

test("mutation: every rule file of v000-base0 has paired behaviour tests", () => {
	assert.deepEqual(ruleKeys(), Object.keys(PAIRED).sort());
});

test("mutation: the paired tests pass against an unmutated copy of the version folder (baseline)", () => {
	const names = [...new Set(Object.values(PAIRED).flat())];
	const r = runPaired(copyVersion(), names);
	assert.equal(r.ran, names.length, `every paired test was selected and ran\n${r.out.slice(-4000)}`);
	assert.equal(r.fail, 0, r.out.slice(-4000));
	assert.equal(r.pass, names.length);
});

for (const key of Object.keys(PAIRED).sort()) {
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
		const r = runPaired(dir, PAIRED[key]!);
		assert.equal(r.ran, PAIRED[key]!.length, `the paired tests were selected and ran\n${r.out.slice(-4000)}`);
		assert.ok(r.fail >= 1, `no paired test of ${key} failed with its handlers replaced by allow-only: the kernel still enforces it\n${r.out.slice(-2000)}`);
	});
}
