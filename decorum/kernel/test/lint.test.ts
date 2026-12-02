// Kernel lints (phase 1 W1.9, Q-M1-8; Q-M1-3's last clause): the import graph of 02-architecture.md section 2
// (K-2, K-6, K-11), that `api.ts` is the frozen contract file byte for byte, and the rule-key detector itself.
// Lints that hold only once task E has wired the hook bus (enforce.ts deleted; no rule-key literal outside the
// allowed files) are in test/lint-end-state.test.ts.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { type ImportEdge, importClosure, importGraph, importsOf, isBare, KERNEL_DIR, ruleKeyUses, show, SRC_DIR, srcFiles } from "./lint-lib.ts";

const graph = importGraph();
const base = (t: string) => t.replace(/\.ts$/, "");
const fails = (edges: ImportEdge[]) => edges.map(show).join("\n");

test("lint: the source tree is read (sanity)", () => {
	const files = srcFiles();
	for (const f of ["api.ts", "trial.ts", "sandbox.ts", "testing.ts", "modes/evomas.ts", "tools/shared.ts"]) assert.ok(files.includes(f), f);
	assert.ok(graph.length > 50, `${graph.length} import edges`);
	// every relative import names an existing source file, so no rule below passes on a misread path
	const missing = graph.filter((e) => e.target !== null && !e.target.startsWith("../") && !files.includes(e.target));
	assert.equal(fails(missing), "");
});

test("lint K-2: no kernel module imports outside kernel/src (no versions/, no test/)", () => {
	assert.equal(fails(graph.filter((e) => e.target !== null && e.target.startsWith("../"))), "");
});

test("lint K-11: only hooks.ts (and testing.ts, the rule-test harness) imports sandbox.ts", () => {
	assert.equal(fails(graph.filter((e) => e.target === "sandbox.ts" && e.from !== "hooks.ts" && e.from !== "testing.ts")), "");
});

test("lint: api.ts imports nothing at value level and no package", () => {
	const edges = importsOf("api.ts");
	assert.equal(fails(edges.filter((e) => !e.typeOnly || isBare(e))), "");
});

test("lint: no kernel module imports main.ts (the CLI) or testing.ts (the rule authors' harness)", () => {
	assert.equal(fails(graph.filter((e) => (e.target === "main.ts" || e.target === "testing.ts") && e.from !== "main.ts")), "");
});

// K-6: single, vote and peer review share agents.ts, limits.ts, workspace.ts, trace.ts and the rulebook accessor
// (options.ts) with forum mode and nothing else; they load no rules and raise no hooks. Also allowed: constants.ts
// (K-5, every constant lives there) and the leaf utilities models.ts and scheduler.ts; trial.ts, rulebook.ts and
// api.ts for types only.
const MODE_VALUE_IMPORTS = new Set(["agents.ts", "limits.ts", "workspace.ts", "trace.ts", "options.ts", "constants.ts", "models.ts", "scheduler.ts"]);
const MODE_TYPE_IMPORTS = new Set([...MODE_VALUE_IMPORTS, "trial.ts", "rulebook.ts", "api.ts"]);
const FORUM_ONLY = (t: string) =>
	["hooks", "sandbox", "registry", "state", "enforce", "testing", "forum", "delivery", "manager_loop", "member_loop"].includes(base(t)) ||
	t.startsWith("tools/") ||
	/state[_-]?(builder|view)/i.test(t) ||
	t.startsWith("../");

// Lead mode (modes/lead.ts, Evolver_prompt PLAN 2) loads no rule and raises no hook either, but it also renders its
// fixed prompt frames (prompts.ts), reads the version's role cards with registry.ts's parser (loadRoleCards and
// readYamlFile: no rule file is loaded) and hands the lead its two tools (tools/lead.ts). Those three, and nothing
// else beyond K-6's shared set, are allowed to it.
const LEAD_MODE_EXTRA = new Set(["prompts.ts", "registry.ts", "tools/lead.ts"]);
const leadExtra = (e: ImportEdge) => e.from === "modes/lead.ts" && LEAD_MODE_EXTRA.has(e.target!);

test("lint K-6 (lead mode): modes/lead.ts imports K-6's shared set plus prompts.ts, registry.ts and tools/lead.ts, and tools/lead.ts only modes/lead.ts and the tools' text helper", () => {
	const lead = graph.filter((e) => e.from === "modes/lead.ts" && e.target !== null);
	assert.ok(lead.some((e) => e.target === "registry.ts"), "modes/lead.ts is linted");
	assert.equal(fails(lead.filter((e) => !LEAD_MODE_EXTRA.has(e.target!) && !(e.typeOnly ? MODE_TYPE_IMPORTS : MODE_VALUE_IMPORTS).has(e.target!))), "");
	const tools = graph.filter((e) => e.from === "tools/lead.ts" && e.target !== null);
	assert.equal(fails(tools.filter((e) => !["modes/lead.ts", "tools/shared.ts", "trial.ts"].includes(e.target!))), "");
});

test("lint K-6: comparison modes (modes/*) import no forum-only module, no rule machinery and no rule", () => {
	const modes = graph.filter((e) => e.from.startsWith("modes/") && e.target !== null && !leadExtra(e));
	assert.ok(modes.some((e) => e.from === "modes/evomas.ts"), "modes/evomas.ts is linted");
	assert.equal(fails(modes.filter((e) => FORUM_ONLY(e.target!))), "", "forum-only imports");
	assert.equal(fails(modes.filter((e) => !(e.typeOnly ? MODE_TYPE_IMPORTS : MODE_VALUE_IMPORTS).has(e.target!))), "", "imports outside K-6's shared set");
});

// The rule machinery stands alone: sandbox.ts, registry.ts, state.ts, api.ts and testing.ts import only each other
// and constants.ts. Nothing of the trial (agents, loops, tools, modes, prompts, the legacy rulebook) leaks in.
const MACHINERY = ["api.ts", "constants.ts", "registry.ts", "sandbox.ts", "state.ts", "testing.ts"];

test("lint: the rule machinery (sandbox, registry, state, api, testing) imports only itself and constants.ts", () => {
	const edges = graph.filter((e) => MACHINERY.includes(e.from) && e.target !== null && !MACHINERY.includes(e.target));
	assert.equal(fails(edges), "");
});

test("lint: testing.ts's import closure has no package import, no rulebook.ts and no pi (it type-checks without node_modules)", () => {
	const closure = importClosure("testing.ts", graph);
	assert.ok(closure.has("sandbox.ts") && closure.has("registry.ts") && closure.has("state.ts"), [...closure].join(", "));
	assert.ok(!closure.has("rulebook.ts"), "rulebook.ts is in testing.ts's closure");
	assert.equal(fails(graph.filter((e) => closure.has(e.from) && isBare(e))), "");
});

// ---------------------------------------------------------------- api.ts is the frozen contract (Q-M1-3)

/** SHA-256 of `git show phase1-contracts:decorum/kernel/src/api.ts`, for checkouts without that tag. */
const FROZEN_API_SHA256 = "aa6e68670d47a780c7ffab556da7e6f96de4b208f91ae71d5e873730a5afaf02";

test("lint Q-M1-3: api.ts is byte-equal to the file tagged phase1-contracts", () => {
	const current = readFileSync(join(SRC_DIR, "api.ts"));
	let frozen: Buffer | null = null;
	try {
		frozen = execFileSync("git", ["show", "phase1-contracts:decorum/kernel/src/api.ts"], { cwd: KERNEL_DIR, stdio: ["ignore", "pipe", "ignore"], maxBuffer: 16 * 1024 * 1024 });
	} catch {
		frozen = null; // no git, or no tag in this checkout (a shallow clone, an export): the committed hash decides
	}
	if (frozen !== null) {
		assert.equal(createHash("sha256").update(frozen).digest("hex"), FROZEN_API_SHA256, "the committed hash matches the tagged file");
		assert.ok(current.equals(frozen), "api.ts differs from git show phase1-contracts:decorum/kernel/src/api.ts");
	}
	assert.equal(createHash("sha256").update(current).digest("hex"), FROZEN_API_SHA256, "api.ts differs from the frozen contract");
});

// ---------------------------------------------------------------- the rule-key detector (used by the end-state lint)

test("lint: the rule-key detector flags reads of rule values and non-hook rule keys, not hook names or kernel options", () => {
	const src = `
		import type { RulebookView } from "./api.ts";
		export function f(rb: RulebookView, rt: { raise(h: string): void }, type: string, d: { rule: string }) {
			rt.raise("task.close");                             // a hook name: not flagged
			const o = rb.forum["member.idle_turns"];             // a kernel option: not flagged
			const a = rb.forum["task.close"];                   // 6: a rule value read (a hook-named key)
			const b = rb.thread_types[type]["thread.join"];      // 7: a thread-type rule value
			const c = rb.thread_types.work["thread.notify"];     // 8: by type name
			const e = { rule: "team.max_live", reason: "r" };    // 9: a non-hook key as a string
			if (d.rule === "role.tools") return 2;              // 10: compared with a non-hook key
			if (d.rule === "trial.end") return 1;               // a hook name as a string: not flagged
			const t = "team.maxima";                             // not a key
			const w = { "team.max": 6, "--set": "forum.team.max=4" }; // an object key, a key in longer text: not flagged
			const s = \`over forum.team.min now\`;               // template text: not flagged
			// rb.forum["team.max"] in a comment is not flagged
			return [o, a, b, c, e, s, t, w];
		}
	`;
	const lines = ruleKeyUses("fixture.ts", src).map((f) => f.line);
	assert.deepEqual(lines, [6, 7, 8, 9, 10]);
});
