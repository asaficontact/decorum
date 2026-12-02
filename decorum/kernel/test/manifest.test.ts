// Version folders (V-1, V-2, V-4; W3.1, W3.2; Q-M3-1): manifest.json against manifest.schema.json's semantics, the
// api_version check, the kernel-hash warning, the entry check of layouts.md 1.1, and decorum/versions/v000-base.

import assert from "node:assert/strict";
import { cpSync, existsSync, readdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { API_VERSION } from "../src/api.ts";
import { hashVersion } from "../src/hash.ts";
import { checkApiVersion, kernelHashWarning, loadVersion, manifestProblems, parseManifest, VERSION_FOLDER_ENTRIES, VersionError, versionEntryProblems } from "../src/manifest.ts";
import type { Manifest } from "../src/manifest.ts";
import { tempDir } from "./helpers.ts";

const DECORUM = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const FIXTURES = join(DECORUM, "evolver", "contracts", "fixtures");
const BASE = join(DECORUM, "versions", "v000-base");
const SHA = "a".repeat(64);
const SHA_B = "b".repeat(64);

function child(over: Record<string, unknown> = {}): Record<string, unknown> {
	return {
		name: "v001-x",
		parent: "v000-base",
		parent_sha256: SHA,
		created_at: "2026-12-02T10:00:00Z",
		api_version: 1,
		kernel_sha256: SHA,
		summary: "s",
		changes: [],
		scores: [],
		...over,
	};
}

const score = (over: Record<string, unknown> = {}) => ({
	dataset: "swebench-pro-v2-evolve@0123456789ab",
	mode: "forum",
	rule_mode: "per_rule",
	rule_modes: { "task.close": "describe_only" },
	attempts: 2,
	pass_rates: [0.5, null],
	mean: 0.5,
	cost_usd: 12.5,
	results_path: "/abs/results.json",
	...over,
});

test("the fixture manifests of the contract parse", () => {
	for (const name of ["v000-base", "v900-fixture"]) {
		const m = parseManifest(readFileSync(join(FIXTURES, name, "manifest.json"), "utf8"));
		assert.equal(m.name, name);
	}
	assert.deepEqual(manifestProblems(child({ scores: [score()], changes: [{ component: "rule", key: "k", what: "w", why: "y" }] })), []);
	// lead mode (Evolver_prompt): a change to the lead's prompt file
	assert.deepEqual(manifestProblems(child({ changes: [{ component: "prompt", key: "playbook/lead.md", what: "w", why: "y" }] })), []);
	assert.deepEqual(manifestProblems(child({ name: "c-hand", parent: "v000-base" })), [], "a comparison rulebook is a version name");
	assert.deepEqual(manifestProblems(child({ created_at: "2026-12-02T10:00:00.123Z", scores: [score({ mean: null, pass_rates: [null] })] })), []);
});

test("every schema violation is named", () => {
	const cases: [Record<string, unknown> | unknown, RegExp][] = [
		[[], /must be a JSON object/],
		[(({ summary: _s, ...rest }) => rest)(child()), /missing "summary"/],
		[child({ extra: 1 }), /unknown member "extra"/],
		[child({ name: "v1-x" }), /manifest\.name/],
		[child({ name: "V001-x" }), /manifest\.name/],
		[child({ name: "c000" }), /manifest\.name/],
		[child({ parent: null, parent_sha256: null }), /parent: must be a version name/],
		[child({ parent_sha256: "ABC" }), /parent_sha256/],
		[{ ...child({ name: "v000-base" }) }, /parent: must be null for v000-base/],
		[child({ created_at: "2026-12-02 10:00:00Z" }), /created_at/],
		[child({ created_at: "2026-12-02T10:00:00+00:00" }), /created_at/],
		[child({ api_version: 0 }), /api_version/],
		[child({ api_version: 1.5 }), /api_version/],
		[child({ api_version: "1" }), /api_version/],
		[child({ kernel_sha256: SHA.slice(1) }), /kernel_sha256/],
		[child({ summary: null }), /summary/],
		[child({ changes: {} }), /changes: must be a list/],
		[child({ changes: [{ component: "playbook", key: "k", what: "w", why: "y" }] }), /changes\[0\]\.component: must be rule, rulebook, thread_type or prompt/],
		[child({ changes: [{ component: "rule", key: "", what: "w", why: "y" }] }), /changes\[0\]\.key/],
		[child({ changes: [{ component: "rule", key: "k", what: "w" }] }), /changes\[0\]: missing "why"/],
		[child({ scores: [score({ dataset: "x@123" })] }), /scores\[0\]\.dataset/],
		[child({ scores: [score({ mode: "solo" })] }), /scores\[0\]\.mode/],
		[child({ scores: [score({ rule_mode: "all" })] }), /scores\[0\]\.rule_mode/],
		[child({ scores: [score({ rule_modes: { a: "enforce" } })] }), /scores\[0\]\.rule_modes/],
		[child({ scores: [score({ attempts: 0 })] }), /scores\[0\]\.attempts/],
		[child({ scores: [score({ pass_rates: [] })] }), /scores\[0\]\.pass_rates/],
		[child({ scores: [score({ pass_rates: [1.5] })] }), /scores\[0\]\.pass_rates/],
		[child({ scores: [score({ mean: -0.1 })] }), /scores\[0\]\.mean/],
		[child({ scores: [score({ cost_usd: -1 })] }), /scores\[0\]\.cost_usd/],
		[child({ scores: [score({ results_path: "" })] }), /scores\[0\]\.results_path/],
		[child({ scores: [{ ...score(), x: 1 }] }), /scores\[0\]: unknown member "x"/],
	];
	for (const [value, re] of cases) {
		const p = manifestProblems(value);
		assert.ok(p.some((x) => re.test(x)), `${JSON.stringify(value)} -> ${JSON.stringify(p)} should match ${re}`);
		assert.throws(() => parseManifest(JSON.stringify(value)), (e: unknown) => e instanceof VersionError && re.test(e.message));
	}
	assert.throws(() => parseManifest("{not json"), /not valid JSON/);
});

test("only v000-base may have a null parent (the legacy root v000-base0 was deleted at M4, W4.14)", () => {
	assert.deepEqual(manifestProblems(child({ name: "v000-base", parent: null, parent_sha256: null })), []);
	assert.ok(manifestProblems(child({ name: "v000-base0", parent: null, parent_sha256: null })).length > 0, "no legacy root any more");
	assert.deepEqual(manifestProblems(child({ name: "v000-base0" })), [], "a version of that name with a parent is an ordinary version");
	assert.ok(manifestProblems(child({ name: "v001-other", parent: null, parent_sha256: null })).length > 0);
});

test("V-4: an unsupported api_version is refused; a kernel-hash mismatch is only a warning", () => {
	const m = parseManifest(JSON.stringify(child())) as Manifest;
	assert.equal(API_VERSION, 1);
	checkApiVersion(m);
	assert.throws(() => checkApiVersion({ ...m, api_version: 2 }), (e: unknown) => e instanceof VersionError && /api_version 2/.test(e.message));
	assert.equal(kernelHashWarning(m, SHA), null);
	assert.match(kernelHashWarning(m, SHA_B) ?? "", /^warning: version v001-x was checked against kernel aaaaaaaaaaaa, this kernel is bbbbbbbbbbbb/);
});

test("V-1: exactly the five entries, of the right kinds", () => {
	const ok = Object.entries(VERSION_FOLDER_ENTRIES).map(([name, kind]) => ({ name, kind }));
	assert.deepEqual(versionEntryProblems(ok), []);
	assert.deepEqual(versionEntryProblems([...ok, { name: ".DS_Store", kind: "file" }]), [
		"unknown entry .DS_Store (a version folder holds only rulebook.yaml, rules, playbook, team, manifest.json)",
	]);
	assert.deepEqual(versionEntryProblems(ok.filter((e) => e.name !== "manifest.json")), ["missing manifest.json"]);
	assert.deepEqual(versionEntryProblems(ok.map((e) => (e.name === "rules" ? { name: "rules", kind: "file" as const } : e))), ["rules must be a folder"]);
	assert.deepEqual(versionEntryProblems(ok.map((e) => (e.name === "team" ? { name: "team", kind: "link" as const } : e))), ["team is a symbolic link"]);
});

/** A copy of the v900-fixture folder to break. */
function fixtureCopy(): string {
	const d = join(tempDir("decorum-version-"), "v900-fixture");
	cpSync(join(FIXTURES, "v900-fixture"), d, { recursive: true });
	return d;
}

test("Q-M3-1 loader: a valid folder loads; each broken folder is a VersionError naming the reason", () => {
	const kernel = JSON.parse(readFileSync(join(FIXTURES, "v900-fixture", "manifest.json"), "utf8")).kernel_sha256;
	const v = loadVersion(fixtureCopy(), kernel);
	assert.equal(v.manifest.name, "v900-fixture");
	assert.equal(v.sha256, "bbc936950d8cad20a70341fe222b7f6bef6074521ad99f64d06453bd5e875539");
	assert.deepEqual(v.warnings, []);
	assert.equal(loadVersion(fixtureCopy(), SHA_B).warnings.length, 1, "a kernel-hash mismatch warns and loads");

	const broken: [string, (d: string) => void, RegExp][] = [
		["unknown top-level entry", (d) => writeFileSync(join(d, "proposal.md"), "x"), /unknown entry proposal\.md/],
		["hidden entry", (d) => writeFileSync(join(d, ".DS_Store"), "x"), /unknown entry \.DS_Store/],
		["missing manifest.json", (d) => rmSync(join(d, "manifest.json")), /missing manifest\.json/],
		["missing rulebook.yaml", (d) => rmSync(join(d, "rulebook.yaml")), /missing rulebook\.yaml/],
		["missing team/", (d) => rmSync(join(d, "team"), { recursive: true }), /missing team/],
		[
			"unsupported api_version",
			(d) => {
				const m = JSON.parse(readFileSync(join(d, "manifest.json"), "utf8"));
				writeFileSync(join(d, "manifest.json"), JSON.stringify({ ...m, api_version: 99 }));
			},
			/api_version 99/,
		],
		["manifest not valid", (d) => writeFileSync(join(d, "manifest.json"), "{}"), /does not match manifest\.schema\.json/],
		["a symbolic link inside", (d) => symlinkSync(join(d, "rulebook.yaml"), join(d, "rules", "x.ts")), /symbolic link/],
	];
	for (const [what, breakIt, re] of broken) {
		const d = fixtureCopy();
		breakIt(d);
		assert.throws(() => loadVersion(d, kernel), (e: unknown) => e instanceof VersionError && re.test(e.message), what);
	}
	assert.throws(() => loadVersion(join(tempDir(), "missing"), kernel), VersionError);
	const f = join(tempDir(), "file");
	writeFileSync(f, "");
	assert.throws(() => loadVersion(f, kernel), /not a folder/);
});

test("W4.14: decorum/versions/v000-base is the complete root version folder with a valid manifest", () => {
	assert.deepEqual(readdirSync(BASE).sort(), ["manifest.json", "playbook", "rulebook.yaml", "rules", "team"]);
	assert.deepEqual(readdirSync(join(BASE, "playbook")).sort(), ["examples", "manager.md", "member.md"]);
	assert.deepEqual(readdirSync(join(BASE, "team")).sort(), ["implementer.md", "investigator.md", "reviewer.md", "tester.md"]);
	const m = parseManifest(readFileSync(join(BASE, "manifest.json"), "utf8"));
	assert.equal(m.name, "v000-base");
	assert.equal(m.parent, null);
	assert.equal(m.parent_sha256, null);
	assert.equal(m.api_version, API_VERSION);
	assert.deepEqual(m.changes, []);
	assert.deepEqual(m.scores, []);
	// The kernel moves on under the version, so its kernel_sha256 is not compared here: a mismatch only warns (V-4),
	// and lock_kernel.sh --relock-versions rewrites it.
	const v = loadVersion(BASE, m.kernel_sha256);
	assert.equal(v.sha256, hashVersion(BASE));
	assert.deepEqual(v.warnings, []);
	assert.ok(!existsSync(join(DECORUM, "versions", "v000-base0")), "v000-base0 is deleted (W4.14)");
});