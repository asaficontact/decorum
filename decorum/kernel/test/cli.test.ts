import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { gitOut, gitRepo, tempDir } from "./helpers.ts";

const MAIN = join(import.meta.dirname, "..", "src", "main.ts");

function cli(args: string[], env: Record<string, string> = {}) {
	const clean = { ...process.env, MOONSHOT_API_KEY: "", OPENROUTER_API_KEY: "", ...env };
	const r = spawnSync(process.execPath, [MAIN, ...args], { encoding: "utf8", env: clean, timeout: 60_000 });
	return { code: r.status, out: r.stdout, err: r.stderr };
}

test("a missing provider key is a configuration error that names the variable", () => {
	const r = cli(["run", "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--authority-model", "moonshotai/kimi-k3", "--worker-model", "moonshotai/kimi-k2.7-code"]);
	assert.equal(r.code, 2);
	assert.match(r.err, /No credentials for provider "moonshotai": set MOONSHOT_API_KEY/);
});

test("an unknown model, a bad rulebook and a missing flag exit 2 with the reason", () => {
	const repo = gitRepo();
	const base = ["run", "--instruction", "x", "--repo", repo, "--out", tempDir(), "--work-dir", tempDir()];
	const unknown = cli([...base, "--mode", "single", "--authority-model", "moonshotai/kimi-k9"], { MOONSHOT_API_KEY: "sk-test" });
	assert.equal(unknown.code, 2);
	assert.match(unknown.err, /pi knows no model "kimi-k9"/);
	const rb = join(tempDir(), "bad.yaml");
	writeFileSync(rb, "review: 2\n");
	const bad = cli([...base, "--rulebook", rb, "--faux", "smoke"]);
	assert.equal(bad.code, 2);
	assert.match(bad.err, /unknown rule "review"/);
	const noRepo = cli(["run", "--instruction", "x", "--out", tempDir()]);
	assert.equal(noRepo.code, 2);
	assert.match(noRepo.err, /--repo is required/);
	const badPolicy = cli([...base, "--faux", "smoke", "--commit-policy", "squash"]);
	assert.equal(badPolicy.code, 2);
	assert.match(badPolicy.err, /--commit-policy must be commit or leave/);
	const badClock = cli([...base, "--faux", "smoke", "--wall-clock-sec", "0"]);
	assert.equal(badClock.code, 2);
	assert.match(badClock.err, /--wall-clock-sec must be a positive number/);
	const noWorker = cli([...base, "--authority-model", "moonshotai/kimi-k3"], { MOONSHOT_API_KEY: "sk-test" });
	assert.equal(noWorker.code, 2);
	assert.match(noWorker.err, /--worker-model is required in forum mode/);
});

test("--faux smoke runs a whole forum trial from the command line and writes the trace", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke"]);
	assert.equal(r.code, 0, r.err);
	for (const f of ["forum.jsonl", "summary.json", "runtime.log"]) assert.ok(existsSync(join(out, f)), f);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.end_reason, "authority_done");
	assert.equal(s.agents.length, 4);
	assert.match(gitOut(repo, "ls-files"), /DECORUM_SMOKE_w1.md/);
});

test("--min-workers, --max-workers, --max-live-workers and --budget-usd set the rulebook's budget for the run", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
		"--min-workers", "2", "--max-workers", "3", "--max-live-workers", "2", "--budget-usd", "4"]);
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.rulebook.budget.min_workers_total, 2);
	assert.equal(s.rulebook.budget.max_workers_total, 3);
	assert.equal(s.rulebook.budget.max_live_workers, 2);
	assert.equal(s.rulebook.budget.usd_per_trial, 4);
	const base = ["run", "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke"];
	const flipped = cli([...base, "--min-workers", "5", "--max-workers", "2"]);
	assert.equal(flipped.code, 2);
	assert.match(flipped.err, /min_workers_total \(5\) is more than budget.max_workers_total \(2\)/);
	const word = cli([...base, "--budget-usd", "lots"]);
	assert.equal(word.code, 2);
	assert.match(word.err, /--budget-usd must be a number, got "lots"/);
});

test("--mode vote --faux smoke runs a whole majority vote from the command line", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
		"--mode", "vote", "--workers", "3", "--instance-id", "smoke__smoke-1", "--commit-policy", "leave"]);
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.mode, "vote");
	assert.equal(s.end_reason, "vote_done");
	assert.deepEqual(s.agents.map((a: { name: string }) => a.name), ["worker1", "worker2", "worker3", "aggregator"]);
	assert.equal(s.evomas.aggregator.same_as, "worker1");
	assert.equal(gitOut(repo, "status", "--porcelain"), "?? DECORUM_SMOKE_worker1.md", "worker1's file, applied and left uncommitted");
	assert.match(readFileSync(join(out, "evomas", "aggregator_prompt.md"), "utf8"), /^Repository: .+\nInstance ID: smoke__smoke-1\n/);
});

test("vote mode checks its flags", () => {
	const base = ["run", "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--mode", "vote"];
	const workers = cli([...base, "--faux", "smoke", "--workers", "0"]);
	assert.equal(workers.code, 2);
	assert.match(workers.err, /--workers must be a whole number from 1 to 20, got "0"/);
	const reserve = cli([...base, "--faux", "smoke", "--aggregator-reserve", "1"]);
	assert.equal(reserve.code, 2);
	assert.match(reserve.err, /--aggregator-reserve must be a share from 0 to 0.9/);
	const noWorker = cli([...base, "--authority-model", "moonshotai/kimi-k2.7-code"], { MOONSHOT_API_KEY: "sk-test" });
	assert.equal(noWorker.code, 2);
	assert.match(noWorker.err, /--worker-model is required in vote mode/);
	const mode = cli([...base.slice(0, -1), "pairs", "--faux", "smoke"]);
	assert.equal(mode.code, 2);
	assert.match(mode.err, /--mode must be forum, single, vote or peer-review/);
});

test("--mode peer-review --faux smoke runs creators, reviewers, revisers and an aggregator from the command line", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
		"--mode", "peer-review", "--workers", "2", "--commit-policy", "leave"]);
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.end_reason, "peer_review_done");
	assert.deepEqual(s.agents.map((a: { name: string }) => a.name), ["creator1", "creator2", "reviewer1", "reviewer2", "reviser1", "reviser2", "aggregator"]);
	assert.equal(s.evomas.reserve, 0.45, "peer review keeps 45% for its three read-only layers by default");
	assert.equal(s.evomas.aggregator.same_as, "creator1");
	assert.equal(gitOut(repo, "status", "--porcelain"), "?? DECORUM_SMOKE_creator1.md");
});

// ---------- rulebook check (R-24, K-8, Q-M1-7) ----------

const V0 = join(import.meta.dirname, "..", "..", "versions", "v000-base0");

/** A copy of v000-base0 with `rules/<name>` replaced (or added) by `text`; `null` deletes the file. */
function versionWith(changes: Record<string, string | null>): string {
	const dir = tempDir("decorum-version-");
	cpSync(V0, dir, { recursive: true, filter: (src) => !src.endsWith(".test.ts") });
	for (const [name, text] of Object.entries(changes)) {
		const file = join(dir, name);
		if (text === null) rmSync(file);
		else writeFileSync(file, text);
	}
	return dir;
}

const ruleText = (key: string, o: { value?: string; dflt?: string; describe?: string; on?: string; tail?: string } = {}) =>
	`import type { RuleFactory } from "../../../kernel/src/api.ts";
const rule: RuleFactory = ({ allow }) => ({
  key: "${key}",
  scope: ["forum"],
  enforcement: "prevented",
  value: ${o.value ?? '{ kind: "enum", values: ["all", "participants"] }'},
  default: ${o.dflt ?? '"all"'},
  describe: ${o.describe ?? '{ all: "All.", participants: "Participants." }'},
  on: ${o.on ?? '{ "thread.read": () => allow() }'},
});
export default rule;
${o.tail ?? ""}`;

test("rulebook check: v000-base0 passes (exit 0)", () => {
	const r = cli(["rulebook", "check", "--version-dir", V0]);
	assert.equal(r.code, 0, r.err);
	assert.match(r.out, /ok: 7 rules \(authority, budget\.max_live_workers, budget\.max_workers_total, budget\.min_workers_total, closing, posting, visibility\)/);
});

test("rulebook check: each registry error exits 2 naming the file (Q-M1-7)", () => {
	const cases: Array<[string, Record<string, string | null>, string, RegExp]> = [
		["default outside the schema", { "rules/visibility.ts": ruleText("visibility", { dflt: '"some"' }) }, "rules/visibility.ts", /default/],
		["unknown hook name", { "rules/visibility.ts": ruleText("visibility", { on: '{ "thread.peek": () => allow() }' }) }, "rules/visibility.ts", /thread\.peek/],
		["missing describe for a value", { "rules/visibility.ts": ruleText("visibility", { describe: '{ all: "All." }' }) }, "rules/visibility.ts", /participants/],
		["file name not equal to key", { "rules/visibility.ts": null, "rules/visible.ts": ruleText("visibility") }, "rules/visible.ts", /visibility/],
		["default export not last", { "rules/visibility.ts": ruleText("visibility", { tail: "const after = 1;\n" }) }, "rules/visibility.ts", /export default/],
		["a value import", { "rules/visibility.ts": `import { x } from "./posting.ts";\n${ruleText("visibility")}` }, "rules/visibility.ts", /import/],
		["a rulebook value outside the spec", { "rulebook.yaml": readFileSync(join(V0, "rulebook.yaml"), "utf8").replace(/^visibility: all/m, "visibility: some") }, "rulebook.yaml", /forum\.visibility: "some"/],
	];
	for (const [what, changes, file, re] of cases) {
		const dir = versionWith(changes);
		const r = cli(["rulebook", "check", "--version-dir", dir]);
		assert.equal(r.code, 2, `${what}: ${r.out}${r.err}`);
		assert.ok(r.err.includes(join(dir, file)), `${what}: names ${file}: ${r.err}`);
		assert.match(r.err, re, what);
	}
	// a duplicate key cannot pass the key = file name check through the CLI; registry.test.ts covers it with a loader
	const missing = cli(["rulebook", "check"]);
	assert.equal(missing.code, 2);
	assert.match(missing.err, /--version-dir is required/);
});

test("a broken rule file in the version folder stops a forum trial before it starts: exit 2 naming the file (R-16)", () => {
	const dir = versionWith({ "rules/posting.ts": ruleText("posting", { dflt: '"nobody"' }) });
	const r = cli(["run", "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke"], { DECORUM_VERSION_DIR: dir });
	assert.equal(r.code, 2, r.err);
	assert.ok(r.err.includes(join(dir, "rules", "posting.ts")), r.err);
});
