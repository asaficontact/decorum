import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { gitOut, gitRepo, tempDir } from "./helpers.ts";

const MAIN = join(import.meta.dirname, "..", "src", "main.ts");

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

function cli(args: string[], env: Record<string, string> = {}) {
	const clean = { ...process.env, MOONSHOT_API_KEY: "", OPENROUTER_API_KEY: "", ...env };
	const r = spawnSync(process.execPath, [MAIN, ...args], { encoding: "utf8", env: clean, timeout: 60_000 });
	return { code: r.status, out: r.stdout, err: r.stderr };
}

test("a missing provider key is a configuration error that names the variable", () => {
	const r = cli(["run", "--version-dir", V0, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--authority-model", "moonshotai/kimi-k3", "--worker-model", "moonshotai/kimi-k2.7-code"]);
	assert.equal(r.code, 2);
	assert.match(r.err, /No credentials for provider "moonshotai": set MOONSHOT_API_KEY/);
});

test("an unknown model, a bad rulebook and a missing flag exit 2 with the reason", () => {
	const repo = gitRepo();
	const base = ["run", "--version-dir", V0, "--instruction", "x", "--repo", repo, "--out", tempDir(), "--work-dir", tempDir()];
	const unknown = cli([...base, "--mode", "single", "--authority-model", "moonshotai/kimi-k9"], { MOONSHOT_API_KEY: "sk-test" });
	assert.equal(unknown.code, 2);
	assert.match(unknown.err, /pi knows no model "kimi-k9"/);
	// the version's rulebook.yaml is the rulebook (W3.1); an unknown key in it exits 2 naming the file
	const badVersion = versionWith({ "rulebook.yaml": "review: 2\n" });
	const bad = cli(["run", "--version-dir", badVersion, ...base.slice(3), "--faux", "smoke"]);
	assert.equal(bad.code, 2);
	assert.match(bad.err, /unknown rule "review"/);
	assert.ok(bad.err.includes(join(badVersion, "rulebook.yaml")), bad.err);
	const noRepo = cli(["run", "--version-dir", V0, "--instruction", "x", "--out", tempDir()]);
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
	const r = cli(["run", "--version-dir", V0, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke"]);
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
	const r = cli(["run", "--version-dir", V0, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
		"--min-workers", "2", "--max-workers", "3", "--max-live-workers", "2", "--budget-usd", "4"]);
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.rulebook.budget.min_workers_total, 2);
	assert.equal(s.rulebook.budget.max_workers_total, 3);
	assert.equal(s.rulebook.budget.max_live_workers, 2);
	assert.equal(s.rulebook.budget.usd_per_trial, 4);
	const base = ["run", "--version-dir", V0, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke"];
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
	const r = cli(["run", "--version-dir", V0, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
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
	const base = ["run", "--version-dir", V0, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--mode", "vote"];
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
	const r = cli(["run", "--version-dir", V0, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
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
	const r = cli(["run", "--version-dir", dir, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke"]);
	assert.equal(r.code, 2, r.err);
	assert.ok(r.err.includes(join(dir, "rules", "posting.ts")), r.err);
});

// ---------- --version-dir (W3.1, B-1; Q-M3-1 through the command line) ----------

const smokeArgs = (version: string, out = tempDir(), mode = "forum") =>
	["run", "--version-dir", version, "--instruction", "Write smoke files.", "--repo", gitRepo(), "--out", out, "--work-dir", tempDir(), "--faux", "smoke", "--mode", mode];

/** A copy of v000-base0 whose manifest.json has these members changed. */
function versionWithManifest(changes: Record<string, unknown>): string {
	const m = { ...JSON.parse(readFileSync(join(V0, "manifest.json"), "utf8")), ...changes };
	return versionWith({ "manifest.json": JSON.stringify(m, null, 2) + "\n" });
}

test("W3.1: --rulebook is removed: it exits 2 naming --version-dir; run without --version-dir exits 2", () => {
	for (const flag of [["--rulebook", join(V0, "rulebook.yaml")], [`--rulebook=${join(V0, "rulebook.yaml")}`]]) {
		const r = cli(["run", "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--faux", "smoke", ...flag]);
		assert.equal(r.code, 2, r.err);
		assert.match(r.err, /--rulebook is removed: give the version folder with --version-dir DIR/);
	}
	const none = cli(["run", "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--faux", "smoke"]);
	assert.equal(none.code, 2);
	assert.match(none.err, /--version-dir is required/);
});

test("Q-M3-1: each broken version folder exits 2 with the reason before the trial starts", () => {
	const unknownEntry = versionWith({ "notes.md": "x\n" });
	const cases: Array<[string, string, RegExp]> = [
		["unknown top-level entry", unknownEntry, /unknown entry notes\.md/],
		["missing manifest.json", versionWith({ "manifest.json": null }), /missing manifest\.json/],
		["missing rulebook.yaml", versionWith({ "rulebook.yaml": null }), /missing rulebook\.yaml/],
		["unsupported api_version", versionWithManifest({ api_version: 2 }), /needs api_version 2; this kernel supports 1/],
		["a manifest that breaks the schema", versionWithManifest({ summary: 3 }), /manifest\.summary: must be a string/],
		["not a folder", join(V0, "rulebook.yaml"), /is not a folder/],
		["no such folder", join(tempDir(), "missing"), /--version-dir .*missing/],
	];
	for (const [what, dir, re] of cases) {
		const out = tempDir();
		const r = cli(smokeArgs(dir, out));
		assert.equal(r.code, 2, `${what}: ${r.out}${r.err}`);
		assert.match(r.err, re, what);
		assert.ok(!existsSync(join(out, "summary.json")) && !existsSync(join(out, "forum.jsonl")), `${what}: no trial ran`);
	}
});

test("Q-M3-1: a kernel-hash mismatch warns (standard error and runtime.log) and the trial runs; an equal hash does not warn", () => {
	const mismatch = versionWithManifest({ kernel_sha256: "0".repeat(64) });
	const out = tempDir();
	const r = cli(smokeArgs(mismatch, out, "single"));
	assert.equal(r.code, 0, r.err);
	const warning = /warning: version v000-base0 was checked against kernel 000000000000, this kernel is [0-9a-f]{12}; running it anyway\./;
	assert.match(r.err, warning);
	assert.match(readFileSync(join(out, "runtime.log"), "utf8"), warning);
	assert.equal(JSON.parse(readFileSync(join(out, "summary.json"), "utf8")).end_reason, "authority_done");
	const kernel = spawnSync(process.execPath, [MAIN, "hash", "kernel"], { encoding: "utf8" }).stdout.trim();
	const equal = versionWithManifest({ kernel_sha256: kernel });
	const quiet = cli(smokeArgs(equal, tempDir(), "single"));
	assert.equal(quiet.code, 0, quiet.err);
	assert.doesNotMatch(quiet.err, /warning: version/);
});

test("W3.1: the trial runs the version folder's rulebook.yaml and its rules; v000-base0's rulebook is base-0", async () => {
	const { BASE_RULEBOOK, loadRulebook } = await import("../src/rulebook.ts");
	assert.deepEqual(loadRulebook(join(V0, "rulebook.yaml")), BASE_RULEBOOK, "v000-base0 runs exactly base-0 (the M0 goldens' rulebook)");
	const yaml = readFileSync(join(V0, "rulebook.yaml"), "utf8").replace(/^  max_live_workers: 4/m, "  max_live_workers: 2").replace(/^name: base-0/m, "name: base-0-two");
	const dir = versionWith({ "rulebook.yaml": yaml });
	const out = tempDir();
	const r = cli(smokeArgs(dir, out));
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.rulebook.name, "base-0-two");
	assert.equal(s.rulebook.budget.max_live_workers, 2);
	assert.match(readFileSync(join(out, "runtime.log"), "utf8"), new RegExp(`version: ${dir.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\(7 rules`));
});

// ---------- main.ts hash (W3.1; contracts/cli.md section 4) ----------

test("main.ts hash kernel | version | tree print what hash.ts computes, one line, exit 0; errors exit 2 with nothing on stdout", async () => {
	const { hashKernel, hashTree, hashVersion } = await import("../src/hash.ts");
	const hash = (...a: string[]) => spawnSync(process.execPath, [MAIN, "hash", ...a], { encoding: "utf8" });
	const want: Array<[string[], string]> = [
		[["kernel"], hashKernel()],
		[["version", V0], hashVersion(V0)],
		[["tree", join(V0, "rules")], hashTree(join(V0, "rules"))],
	];
	for (const [argv, sha] of want) {
		const r = hash(...argv);
		assert.equal(r.status, 0, r.stderr);
		assert.equal(r.stdout, `${sha}\n`, argv.join(" "));
		assert.equal(r.stderr, "");
	}
	for (const argv of [["version", join(tempDir(), "missing")], [], ["nope"], ["kernel", "x"], ["version", V0, "--x"]]) {
		const r = hash(...argv);
		assert.equal(r.status, 2, JSON.stringify(argv));
		assert.equal(r.stdout, "");
		assert.match(r.stderr, /^hash: /);
	}
});

test("main.ts hash loads no npm package: it runs in a copy of the kernel without node_modules", () => {
	const root = tempDir("decorum-hash-tree-");
	const decorum = join(import.meta.dirname, "..", "..");
	cpSync(join(decorum, "kernel"), join(root, "kernel"), { recursive: true, filter: (src) => !src.includes("node_modules") });
	if (existsSync(join(decorum, "prompts"))) cpSync(join(decorum, "prompts"), join(root, "prompts"), { recursive: true }); // from M2
	assert.ok(!existsSync(join(root, "kernel", "node_modules")));
	const inCopy = spawnSync(process.execPath, [join(root, "kernel", "src", "main.ts"), "hash", "kernel"], { encoding: "utf8" });
	assert.equal(inCopy.status, 0, inCopy.stderr);
	const here = spawnSync(process.execPath, [MAIN, "hash", "kernel"], { encoding: "utf8" });
	assert.equal(inCopy.stdout, here.stdout, "the copy has the same kernel files, so the same hash");
});
