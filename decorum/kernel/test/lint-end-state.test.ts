// Kernel lints that hold only at the end of M1, once task E (W1.3/1.5/1.7/1.8) has wired the hook bus and deleted
// enforce.ts (phase 1 W1.9, Q-M1-8, 02-architecture.md K-1, K-11). Committed as `.pending` so the suite stays green
// on the tree before E; rename to lint-end-state.test.ts when E lands (or fold these tests into lint.test.ts).

import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { importGraph, importsOf, RULE_KEY_ALLOWED_FILES, ruleKeyViolations, show, showFinding, SRC_DIR, srcFiles } from "./lint-lib.ts";

const graph = importGraph();

test("lint end state: enforce.ts is deleted and no kernel module imports it", () => {
	assert.ok(!existsSync(join(SRC_DIR, "enforce.ts")), "src/enforce.ts still exists");
	assert.equal(graph.filter((e) => e.target === "enforce.ts").map(show).join("\n"), "");
});

test("lint end state K-11: hooks.ts exists and is the kernel's one importer of sandbox.ts", () => {
	assert.ok(srcFiles().includes("hooks.ts"), "src/hooks.ts does not exist");
	assert.ok(importsOf("hooks.ts").some((e) => e.target === "sandbox.ts" && !e.typeOnly), "hooks.ts does not import sandbox.ts");
	assert.deepEqual([...new Set(graph.filter((e) => e.target === "sandbox.ts").map((e) => e.from))].sort(), ["hooks.ts", "testing.ts"]);
});

test(`lint end state Q-M1-8: no rule-key literal in kernel/src outside ${RULE_KEY_ALLOWED_FILES.join(", ")}`, () => {
	assert.equal(ruleKeyViolations().map(showFinding).join("\n"), "");
});
