import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { gitOut, gitRepo, tempDir } from "./helpers.ts";

const MAIN = join(import.meta.dirname, "..", "src", "main.ts");

/** v000-base (base-1): the default version from M4 (W4.14). */
const V = join(import.meta.dirname, "..", "..", "versions", "v000-base");
/** A rulebook in the base-0 format of M1 to M3 (v000-base0's, deleted at M4 W4.14): every command refuses it. */
const BASE0_RULEBOOK_YAML = "name: base-0\nvisibility: all\nposting: all\nworkspace: shared\nclosing: self\nauthority: manager\nbudget:\n  usd_per_trial: 10\n";

/** A copy of v000-base with `<name>` replaced (or added) by `text`; `null` deletes the file. */
function versionWith(changes: Record<string, string | null>, from = V): string {
	const dir = tempDir("decorum-version-");
	cpSync(from, dir, { recursive: true, filter: (src) => !src.endsWith(".test.ts") });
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
	const r = cli(["run", "--version-dir", V, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--authority-model", "moonshotai/kimi-k3", "--worker-model", "moonshotai/kimi-k2.7-code"]);
	assert.equal(r.code, 2);
	assert.match(r.err, /No credentials for provider "moonshotai": set MOONSHOT_API_KEY/);
});

test("an unknown model, a bad rulebook and a missing flag exit 2 with the reason", () => {
	const repo = gitRepo();
	const base = ["run", "--version-dir", V, "--instruction", "x", "--repo", repo, "--out", tempDir(), "--work-dir", tempDir()];
	const unknown = cli([...base, "--mode", "single", "--authority-model", "moonshotai/kimi-k9"], { MOONSHOT_API_KEY: "sk-test" });
	assert.equal(unknown.code, 2);
	assert.match(unknown.err, /pi knows no model "kimi-k9"/);
	// the version's rulebook.yaml is the rulebook (W3.1); an unknown key in it exits 2 naming the file
	const badVersion = versionWith({ "rulebook.yaml": readFileSync(join(V, "rulebook.yaml"), "utf8").replace(/^forum:\n/m, "forum:\n  review: 2\n") });
	const bad = cli(["run", "--version-dir", badVersion, ...base.slice(3), "--faux", "smoke"]);
	assert.equal(bad.code, 2);
	assert.match(bad.err, /forum\.review: unknown key/);
	assert.ok(bad.err.includes(join(badVersion, "rulebook.yaml")), bad.err);
	const noRepo = cli(["run", "--version-dir", V, "--instruction", "x", "--out", tempDir()]);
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
	assert.match(noWorker.err, /--member-model \(or --worker-model\) is required in forum mode/);
});

test("--faux smoke runs a whole forum v2 trial (base-1) from the command line and writes a schema 2 trace", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--version-dir", V, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke"]);
	assert.equal(r.code, 0, r.err);
	for (const f of ["forum.jsonl", "summary.json", "runtime.log"]) assert.ok(existsSync(join(out, f)), f);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.schema_version, 2);
	assert.equal(s.end_reason, "manager_done");
	assert.equal(s.valid, true);
	assert.equal(s.version.name, "v000-base");
	assert.deepEqual(s.members.map((m: { name: string }) => m.name), ["m1", "m2", "m3"], "base-1's team.min is 3: three members, named m1, m2, ...");
	assert.ok(s.members.every((m: { spawned_by: unknown }) => typeof m.spawned_by === "string"), "each member names the manager's tool call that spawned it");
	const files = gitOut(repo, "ls-files");
	for (const k of ["K1", "K2", "K3"]) assert.match(files, new RegExp(`DECORUM_SMOKE_${k}\\.md`));
});

test("B-1 (M4 review): without --max-authority-wakes the manager wake limit (MANAGER_WAKES_MAX = 60) holds on the command line", () => {
	// the smoke manager ends its turn once its work is done; team.min=4 (its plan starts 3 members) refuses trial.end
	// each time, so it is sent back until the wake limit ends the trial, well before the 20 s wall clock
	const out = tempDir();
	const r = cli(["run", "--version-dir", V, "--instruction", "Write smoke files.", "--repo", gitRepo(), "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
		"--set", "forum.team.min=4", "--wall-clock-sec", "20"]);
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.end_reason, "manager_wake_limit");
	assert.equal(s.manager_wakes, 60);
	assert.equal(s.kernel.constants.MANAGER_WAKES_MAX, 60);
	// the flag, when given, still sets the limit
	const out2 = tempDir();
	const r2 = cli(["run", "--version-dir", V, "--instruction", "Write smoke files.", "--repo", gitRepo(), "--out", out2, "--work-dir", tempDir(), "--faux", "smoke",
		"--set", "forum.team.min=4", "--wall-clock-sec", "20", "--max-authority-wakes", "2"]);
	assert.equal(r2.code, 0, r2.err);
	const s2 = JSON.parse(readFileSync(join(out2, "summary.json"), "utf8"));
	assert.deepEqual([s2.end_reason, s2.manager_wakes], ["manager_wake_limit", 2]);
	assert.equal(cli(["run", "--version-dir", V, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--faux", "smoke", "--max-authority-wakes", "lots"]).code, 2);
});

test("--min-workers, --max-workers, --max-live-workers and --budget-usd are --set aliases in forum mode (R-25): the resolved rulebook and rulebook_overrides carry them", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--version-dir", V, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
		"--min-workers", "2", "--max-workers", "3", "--max-live-workers", "2", "--budget-usd", "4"]);
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.rulebook.forum["team.min"], 2);
	assert.equal(s.rulebook.forum["team.max"], 3);
	assert.equal(s.rulebook.forum["team.max_live"], 2);
	assert.equal(s.rulebook.limits.usd_per_trial, 4);
	assert.deepEqual(s.rulebook_overrides, { "forum.team.min": 2, "forum.team.max": 3, "forum.team.max_live": 2, "limits.usd_per_trial": 4 });
	assert.equal(s.end_reason, "manager_done");
	assert.ok(s.peak_live_members <= 2, `team.max_live 2 holds: peak ${s.peak_live_members}`);
	const base = ["run", "--version-dir", V, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke"];
	const flipped = cli([...base, "--min-workers", "5", "--max-workers", "2"]);
	assert.equal(flipped.code, 2);
	assert.match(flipped.err, /forum\.team\.min \(5\) is above forum\.team\.max \(2\) \(R-22\)/);
	const word = cli([...base, "--budget-usd", "lots"]);
	assert.equal(word.code, 2);
	assert.match(word.err, /limits\.usd_per_trial: "lots" is not a number > 0 or null/);
});

test("Q-M4-9: --set and the legacy budget flags give the same resolved rulebook; an invalid override exits 2 before the trial", () => {
	const run = (mode: string, flags: string[]) => {
		const out = tempDir();
		const r = cli([...smokeArgs(V, out, mode), "--commit-policy", "leave", ...flags]);
		assert.equal(r.code, 0, r.err);
		return JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	};
	const legacy = run("single", ["--min-workers", "2", "--max-workers", "4", "--max-live-workers", "2", "--budget-usd", "3"]);
	const set = run("single", ["--set", "forum.team.min=2", "--set", "forum.team.max=4", "--set", "forum.team.max_live=2", "--set", "limits.usd_per_trial=3"]);
	assert.deepEqual(legacy.rulebook, set.rulebook);
	assert.equal(set.rulebook.budget.max_workers_total, 4);
	assert.match(set.rulebook.description, /\(set for this run: forum\.team\.min=2, forum\.team\.max=4, forum\.team\.max_live=2, limits\.usd_per_trial=3\)$/);
	for (const [flags, re] of [
		[["--set", "forum.team.max=lots"], /forum\.team\.max: "lots" is not an integer/],
		[["--set", "forum.task.nope=1"], /forum\.task\.nope: unknown key/],
		[["--set", "forum.task.files=off"], /the unquoted value off is a boolean in YAML 1\.1/],
		[["--max-workers", "4", "--set", "forum.team.max=5"], /forum\.team\.max is set twice with different values/],
	] as Array<[string[], RegExp]>) {
		const out = tempDir();
		const r = cli([...smokeArgs(V, out), ...flags]);
		assert.equal(r.code, 2, `${flags.join(" ")}: ${r.err}`);
		assert.match(r.err, re);
		assert.ok(!existsSync(join(out, "summary.json")), "no trial ran");
	}
});

test("B-1: --manager-model, --member-model, --manager-thinking, --member-thinking are aliases; both names must agree", () => {
	const base = ["run", "--version-dir", V, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir()];
	const alias = cli([...base, "--manager-model", "moonshotai/kimi-k3", "--member-model", "moonshotai/kimi-k2.7-code"]);
	assert.equal(alias.code, 2);
	assert.match(alias.err, /No credentials for provider "moonshotai": set MOONSHOT_API_KEY/, "the aliases reach the model resolution");
	const clash = cli([...base, "--faux", "smoke", "--authority-thinking", "high", "--manager-thinking", "low"]);
	assert.equal(clash.code, 2);
	assert.match(clash.err, /--authority-thinking and --manager-thinking name the same setting; given "high" and "low"/);
	const level = cli([...base, "--faux", "smoke", "--member-thinking", "huge"]);
	assert.equal(level.code, 2);
	assert.match(level.err, /--worker-thinking must be one of/);
	const same = cli([...base, "--faux", "smoke", "--mode", "single", "--authority-thinking", "low", "--manager-thinking", "low"]);
	assert.equal(same.code, 0, same.err);
});

test("K-7a --rule-mode on the command line: an unknown key or all=silent exits 2 before the trial; comparison modes accept only all=enforce", () => {
	for (const [mode, entries, re] of [
		["forum", ["task.nope=describe_only"], /no rule "task\.nope"/],
		["forum", ["all=silent"], /not available in phase 1 \(P2\)/],
		["single", ["task.close=describe_only"], /--mode single loads no rule; only all=enforce is accepted/],
		["vote", ["all=describe_only"], /--mode vote loads no rule/],
	] as Array<[string, string[], RegExp]>) {
		const out = tempDir();
		const r = cli([...smokeArgs(V, out, mode), ...entries.flatMap((e) => ["--rule-mode", e])]);
		assert.equal(r.code, 2, `${mode} ${entries}: ${r.err}`);
		assert.match(r.err, re);
		assert.ok(!existsSync(join(out, "summary.json")), "no trial ran");
	}
	const single = cli([...smokeArgs(V, tempDir(), "single"), "--rule-mode", "all=enforce"]);
	assert.equal(single.code, 0, single.err);
});

test("--mode vote --faux smoke runs a whole majority vote from the command line", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--version-dir", V, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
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
	const base = ["run", "--version-dir", V, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--mode", "vote"];
	const workers = cli([...base, "--faux", "smoke", "--workers", "0"]);
	assert.equal(workers.code, 2);
	assert.match(workers.err, /--workers must be a whole number from 1 to 20, got "0"/);
	const reserve = cli([...base, "--faux", "smoke", "--aggregator-reserve", "1"]);
	assert.equal(reserve.code, 2);
	assert.match(reserve.err, /--aggregator-reserve must be a share from 0 to 0.9/);
	const noWorker = cli([...base, "--authority-model", "moonshotai/kimi-k2.7-code"], { MOONSHOT_API_KEY: "sk-test" });
	assert.equal(noWorker.code, 2);
	assert.match(noWorker.err, /--member-model \(or --worker-model\) is required in vote mode/);
	const mode = cli([...base.slice(0, -1), "pairs", "--faux", "smoke"]);
	assert.equal(mode.code, 2);
	assert.match(mode.err, /--mode must be forum, single, vote, peer-review or lead, got "pairs"/);
});

test("--mode peer-review --faux smoke runs creators, reviewers, revisers and an aggregator from the command line", () => {
	const repo = gitRepo();
	const out = tempDir();
	const r = cli(["run", "--version-dir", V, "--instruction", "Write smoke files.", "--repo", repo, "--out", out, "--work-dir", tempDir(), "--faux", "smoke",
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

test("rulebook check: v000-base (base-1) passes with the kernel options (exit 0); a rulebook in the base-0 format of M1 to M3 is refused", () => {
	const r = cli(["rulebook", "check", "--version-dir", V]);
	assert.equal(r.code, 0, r.err);
	assert.match(r.out, /ok: 19 rules \(manager\.edits, .*, trial\.end\), rulebook "base-1", 2 thread types, 4 role cards \(implementer, investigator, reviewer, tester\), rule mode enforce/);
	const modes = cli(["rulebook", "check", "--version-dir", V, "--rule-mode", "task.close=describe_only", "--set", "forum.team.max=4"]);
	assert.equal(modes.code, 0, modes.err);
	assert.match(modes.out, /rule mode per_rule/);
	const legacy = cli(["rulebook", "check", "--version-dir", versionWith({ "rulebook.yaml": BASE0_RULEBOOK_YAML })]);
	assert.equal(legacy.code, 2);
	assert.match(legacy.err, /unknown top-level section "visibility" \(R-17\)/);
});

test("R-24 rulebook complete prints a complete rulebook in canonical order; completing it again changes nothing", () => {
	const partial = versionWith({ "rulebook.yaml": readFileSync(join(V, "rulebook.yaml"), "utf8").replace(/^  team\.spawn: .*\n/m, "").replace(/team\.min: 3 /, "team.min: 2 ") });
	const r = cli(["rulebook", "complete", "--version-dir", partial]);
	assert.equal(r.code, 0, r.err);
	assert.match(r.out, /^  team\.spawn: on_assign$/m);
	assert.match(r.out, /^  team\.min: 2$/m);
	const again = cli(["rulebook", "complete", "--version-dir", versionWith({ "rulebook.yaml": r.out })]);
	assert.equal(again.out, r.out);
	const broken = cli(["rulebook", "complete", "--version-dir", versionWith({ "rulebook.yaml": readFileSync(join(V, "rulebook.yaml"), "utf8").replace(/task\.close: self /, "task.close: never") })]);
	assert.equal(broken.code, 2);
	assert.match(broken.err, /forum\.task\.close: "never" is not one of/);
});

test("rulebook check: each registry error exits 2 naming the file (Q-M1-7)", () => {
	const cases: Array<[string, Record<string, string | null>, string, RegExp]> = [
		["default outside the schema", { "rules/thread.read.ts": ruleText("thread.read", { dflt: '"some"' }) }, "rules/thread.read.ts", /default/],
		["unknown hook name", { "rules/thread.read.ts": ruleText("thread.read", { on: '{ "thread.peek": () => allow() }' }) }, "rules/thread.read.ts", /thread\.peek/],
		["missing describe for a value", { "rules/thread.read.ts": ruleText("thread.read", { describe: '{ all: "All." }' }) }, "rules/thread.read.ts", /participants/],
		["file name not equal to key", { "rules/thread.read.ts": null, "rules/thread.reads.ts": ruleText("thread.read") }, "rules/thread.reads.ts", /thread\.read/],
		["default export not last", { "rules/thread.read.ts": ruleText("thread.read", { tail: "const after = 1;\n" }) }, "rules/thread.read.ts", /export default/],
		["a value import", { "rules/thread.read.ts": `import { x } from "./thread.post.ts";\n${ruleText("thread.read")}` }, "rules/thread.read.ts", /import/],
		["a rulebook value outside the spec", { "rulebook.yaml": readFileSync(join(V, "rulebook.yaml"), "utf8").replace(/thread\.read: all /, "thread.read: some") }, "rulebook.yaml", /forum\.thread\.read: "some"/],
		["a missing kernel option", { "rulebook.yaml": readFileSync(join(V, "rulebook.yaml"), "utf8").replace(/^  team\.spawn: .*\n/m, "") }, "rulebook.yaml", /forum\.team\.spawn: missing/],
		["a malformed role card", { "team/tester.md": "no front matter\n" }, "team/tester.md", /front matter.*C-8/],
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
	const dir = versionWith({ "rules/thread.post.ts": ruleText("thread.post", { dflt: '"nobody"' }) });
	const r = cli(["run", "--version-dir", dir, "--instruction", "x", "--repo", gitRepo(), "--out", tempDir(), "--work-dir", tempDir(), "--faux", "smoke"]);
	assert.equal(r.code, 2, r.err);
	assert.ok(r.err.includes(join(dir, "rules", "thread.post.ts")), r.err);
});

// ---------- --version-dir (W3.1, B-1; Q-M3-1 through the command line) ----------

const smokeArgs = (version: string, out = tempDir(), mode = "forum") =>
	["run", "--version-dir", version, "--instruction", "Write smoke files.", "--repo", gitRepo(), "--out", out, "--work-dir", tempDir(), "--faux", "smoke", "--mode", mode];

/** A copy of v000-base whose manifest.json has these members changed. */
function versionWithManifest(changes: Record<string, unknown>): string {
	const m = { ...JSON.parse(readFileSync(join(V, "manifest.json"), "utf8")), ...changes };
	return versionWith({ "manifest.json": JSON.stringify(m, null, 2) + "\n" });
}

test("W3.1: --rulebook is removed: it exits 2 naming --version-dir; run without --version-dir exits 2", () => {
	for (const flag of [["--rulebook", join(V, "rulebook.yaml")], [`--rulebook=${join(V, "rulebook.yaml")}`]]) {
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
		["not a folder", join(V, "rulebook.yaml"), /is not a folder/],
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
	const warning = /warning: version v000-base was checked against kernel 000000000000, this kernel is [0-9a-f]{12}; running it anyway\./;
	assert.match(r.err, warning);
	assert.match(readFileSync(join(out, "runtime.log"), "utf8"), warning);
	assert.equal(JSON.parse(readFileSync(join(out, "summary.json"), "utf8")).end_reason, "authority_done");
	const kernel = spawnSync(process.execPath, [MAIN, "hash", "kernel"], { encoding: "utf8" }).stdout.trim();
	const equal = versionWithManifest({ kernel_sha256: kernel });
	const quiet = cli(smokeArgs(equal, tempDir(), "single"));
	assert.equal(quiet.code, 0, quiet.err);
	assert.doesNotMatch(quiet.err, /warning: version/);
});

test("W3.1: the trial runs the version folder's rulebook.yaml and its rules", () => {
	const yaml = readFileSync(join(V, "rulebook.yaml"), "utf8").replace(/team\.max_live: 4 /, "team.max_live: 2 ").replace(/^name: base-1/m, "name: base-1-two");
	const dir = versionWith({ "rulebook.yaml": yaml });
	const out = tempDir();
	const r = cli(smokeArgs(dir, out));
	assert.equal(r.code, 0, r.err);
	const s = JSON.parse(readFileSync(join(out, "summary.json"), "utf8"));
	assert.equal(s.rulebook.name, "base-1-two");
	assert.equal(s.rulebook.forum["team.max_live"], 2);
	assert.deepEqual(s.rulebook_overrides, {}, "a value from the version's rulebook.yaml is not an override");
	assert.ok(s.peak_live_members <= 2, `team.max_live 2 holds: peak ${s.peak_live_members}`);
	assert.match(readFileSync(join(out, "runtime.log"), "utf8"), new RegExp(`version: ${dir.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\(19 rules`));
});

// ---------- main.ts hash (W3.1; contracts/cli.md section 4) ----------

test("main.ts hash kernel | version | tree print what hash.ts computes, one line, exit 0; errors exit 2 with nothing on stdout", async () => {
	const { hashKernel, hashTree, hashVersion } = await import("../src/hash.ts");
	const hash = (...a: string[]) => spawnSync(process.execPath, [MAIN, "hash", ...a], { encoding: "utf8" });
	const want: Array<[string[], string]> = [
		[["kernel"], hashKernel()],
		[["version", V], hashVersion(V)],
		[["tree", join(V, "rules")], hashTree(join(V, "rules"))],
	];
	for (const [argv, sha] of want) {
		const r = hash(...argv);
		assert.equal(r.status, 0, r.stderr);
		assert.equal(r.stdout, `${sha}\n`, argv.join(" "));
		assert.equal(r.stderr, "");
	}
	for (const argv of [["version", join(tempDir(), "missing")], [], ["nope"], ["kernel", "x"], ["version", V, "--x"]]) {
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
