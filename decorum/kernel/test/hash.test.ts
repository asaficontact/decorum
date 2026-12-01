// Content hashes (V-3, W3.1; Q-M3-2): src/hash.ts against the test vectors of contracts/layouts.md 4.6, the fixed
// fixture hashes of layouts.md 1.6, and the reference implementation contracts/tests/reference_hash.py on generated
// trees and on every error case it defines (symbolic links, non-regular files, missing paths, non-UTF-8 names, NFC
// collisions). The reference is run with python3 (standard library only).

import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { decorumRoot, digestFiles, EMPTY_SHA256, hashKernel, hashTree, hashVersion, nfcName, normaliseContent, runHash } from "../src/hash.ts";

/** A fresh temporary folder. Defined here, not imported from helpers.ts, so this file loads no npm package and runs in
 * a container without the kernel's node_modules (test/hash-docker-check.sh). */
function tempDir(prefix = "decorum-test-"): string {
	return mkdtempSync(join(tmpdir(), prefix));
}

const KERNEL = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DECORUM = resolve(KERNEL, "..");
const CONTRACTS = join(DECORUM, "evolver", "contracts");
const REFERENCE = join(CONTRACTS, "tests", "reference_hash.py");
const PYTHON = process.env.DECORUM_PYTHON ?? "python3";

type Cmd = "tree" | "version" | "kernel";

/** The reference implementation's answer: its stdout line and exit code. */
function reference(cmd: Cmd, path: string): { code: number; out: string } {
	const r = spawnSync(PYTHON, [REFERENCE, cmd, path], { encoding: "utf8", env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" } });
	if (r.error) throw r.error;
	return { code: r.status ?? -1, out: r.stdout };
}

/** Ours, through the command function (the decorum/ folder is the path for `kernel`, as the reference takes it). */
function ours(cmd: Cmd, path: string): { code: number; out: string } {
	const r = cmd === "kernel" ? runHash(["kernel"], path) : runHash([cmd, path]);
	return { code: r.exitCode, out: r.stdout };
}

function assertParity(cmd: Cmd, path: string, label = path): string {
	const want = reference(cmd, path);
	const got = ours(cmd, path);
	assert.deepEqual(got, want, `${cmd} ${label}: ours ${JSON.stringify(got)} vs reference ${JSON.stringify(want)}`);
	return got.out.trim();
}

function writeTree(dest: string, files: Record<string, string | Buffer>, emptyDirs: string[] = []): string {
	for (const [rel, content] of Object.entries(files)) {
		mkdirSync(dirname(join(dest, rel)), { recursive: true });
		writeFileSync(join(dest, rel), content);
	}
	for (const d of emptyDirs) mkdirSync(join(dest, d), { recursive: true });
	return dest;
}

interface Vectors {
	trees: Record<string, { files: Record<string, string>; empty_dirs?: string[] }>;
	expected: { command: Cmd; tree: string; path: string; sha256: string }[];
}

function vectors(): Vectors {
	const m = /```json hash-vectors\n([\s\S]*?)\n```/.exec(readFileSync(join(CONTRACTS, "layouts.md"), "utf8"));
	assert.ok(m, "layouts.md has a `json hash-vectors` block");
	return JSON.parse(m[1]) as Vectors;
}

test("the test vectors of layouts.md 4.6 hash to their expected values, and the reference agrees", () => {
	const v = vectors();
	const root = tempDir("decorum-hash-vectors-");
	for (const [name, spec] of Object.entries(v.trees)) writeTree(join(root, name), spec.files, spec.empty_dirs ?? []);
	assert.equal(v.expected.length, 9);
	for (const c of v.expected) {
		const target = c.path ? join(root, c.tree, c.path) : join(root, c.tree);
		const got = runHash(c.command === "kernel" ? ["kernel"] : [c.command, target], target);
		assert.deepEqual(got, { exitCode: 0, stdout: `${c.sha256}\n`, stderr: "" }, `${c.command} ${c.tree}/${c.path}`);
		assert.equal(assertParity(c.command, target), c.sha256);
	}
});

test("Q-M3-2: the committed vectors (CR LF content, a decomposed file name) and fixture folders through `main.ts hash` equal their committed values (no reference needed: test/hash-docker-check.sh runs this on Linux)", () => {
	const v = vectors();
	const root = tempDir("decorum-hash-cli-");
	for (const [name, spec] of Object.entries(v.trees)) writeTree(join(root, name), spec.files, spec.empty_dirs ?? []);
	const main = join(KERNEL, "src", "main.ts");
	for (const c of v.expected) {
		const target = c.path ? join(root, c.tree, c.path) : join(root, c.tree);
		// `hash kernel` hashes the tree main.ts lies in, so a vector's kernel tree is checked through runHash's root
		const got = c.command === "kernel" ? runHash(["kernel"], target).stdout : execFileSync(process.execPath, [main, "hash", c.command, target], { encoding: "utf8" });
		assert.equal(got, `${c.sha256}\n`, `${c.command} ${c.tree}/${c.path}`);
	}
	const fixtures: Array<[string, string]> = [
		["v000-base", "9a83724cf3c3b4d36707aec8cb799de59dc753b748a5044356ac03f7d053054e"],
		["v900-fixture", "bbc936950d8cad20a70341fe222b7f6bef6074521ad99f64d06453bd5e875539"],
	];
	for (const [name, sha] of fixtures) assert.equal(execFileSync(process.execPath, [main, "hash", "version", join(CONTRACTS, "fixtures", name)], { encoding: "utf8" }), `${sha}\n`, name);
});

test("the fixture version folders hash to the fixed values of layouts.md 1.6 and cli.md 4", () => {
	assert.equal(hashVersion(join(CONTRACTS, "fixtures", "v000-base")), "9a83724cf3c3b4d36707aec8cb799de59dc753b748a5044356ac03f7d053054e");
	assert.equal(hashVersion(join(CONTRACTS, "fixtures", "v900-fixture")), "bbc936950d8cad20a70341fe222b7f6bef6074521ad99f64d06453bd5e875539");
	const parent = JSON.parse(readFileSync(join(CONTRACTS, "fixtures", "v900-fixture", "manifest.json"), "utf8")).parent_sha256;
	assert.equal(parent, hashVersion(join(CONTRACTS, "fixtures", "v000-base")));
});

test("the real tree: hash kernel, hash tree of the kernel package and of each version folder agree with the reference", () => {
	assert.equal(decorumRoot(), DECORUM);
	const k = assertParity("kernel", DECORUM);
	assert.equal(hashKernel(), k);
	assertParity("tree", KERNEL); // node_modules is skipped without being read
	assertParity("tree", join(DECORUM, "evolver", "contracts"));
	for (const name of readdirSync(join(DECORUM, "versions"), { withFileTypes: true })) {
		if (!name.isDirectory()) continue;
		assertParity("version", join(DECORUM, "versions", name.name));
		assertParity("tree", join(DECORUM, "versions", name.name));
	}
});

test("the command prints one line and exits 0; run directly (`node src/hash.ts`) it does the same", () => {
	const r = runHash(["kernel"]);
	assert.equal(r.exitCode, 0);
	assert.match(r.stdout, /^[0-9a-f]{64}\n$/);
	const out = execFileSync(process.execPath, [join(KERNEL, "src", "hash.ts"), "kernel"], { encoding: "utf8" });
	assert.equal(out, r.stdout);
	const bad = spawnSync(process.execPath, [join(KERNEL, "src", "hash.ts"), "version", join(tempDir(), "missing")], { encoding: "utf8" });
	assert.equal(bad.status, 2);
	assert.equal(bad.stdout, "");
	assert.match(bad.stderr, /no such file or folder/);
});

test("usage errors exit 2 with nothing on standard output", () => {
	for (const argv of [[], ["nope"], ["version"], ["tree"], ["version", "a", "b"], ["kernel", "x"], ["tree", "--x"], ["--help"], ["version", ""]]) {
		const r = runHash(argv);
		assert.equal(r.exitCode, 2, JSON.stringify(argv));
		assert.equal(r.stdout, "");
		assert.match(r.stderr, /^hash: /);
	}
});

test("normalisation: CR LF becomes LF, a lone CR stays, nothing else changes", () => {
	assert.deepEqual(normaliseContent(Buffer.from("a\r\nb\rc\r\r\n\n")), Buffer.from("a\nb\rc\r\n\n"));
	assert.deepEqual(normaliseContent(Buffer.from([0xef, 0xbb, 0xbf, 0x0d])), Buffer.from([0xef, 0xbb, 0xbf, 0x0d]));
	assert.equal(digestFiles(new Map()), EMPTY_SHA256);
	const d = tempDir();
	writeTree(d, {}, ["x/y"]);
	assert.equal(hashTree(d), EMPTY_SHA256, "a folder with no files hashes to the empty stream");
	assert.equal(hashVersion(d), EMPTY_SHA256);
});

test("Q-M3-2: kernel/src and prompts bytes change the kernel hash; manifest.json does not change the version hash; a rule file does", () => {
	const d = writeTree(tempDir(), {
		"kernel/src/main.ts": "x\n",
		"kernel/package.json": "{}\n",
		"kernel/test/a.test.ts": "t\n",
		"prompts/m.md.j2": "p\n",
		"versions/v001-x/rulebook.yaml": "a: 1\n",
		"versions/v001-x/rules/k.ts": "r\n",
		"versions/v001-x/manifest.json": "{}\n",
	});
	const k0 = hashKernel(d);
	writeFileSync(join(d, "kernel/test/a.test.ts"), "changed\n");
	assert.equal(hashKernel(d), k0, "kernel/test is not in the kernel hash");
	writeFileSync(join(d, "kernel/src/main.ts"), "y\n");
	const k1 = hashKernel(d);
	assert.notEqual(k1, k0);
	writeFileSync(join(d, "prompts/m.md.j2"), "q\n");
	assert.notEqual(hashKernel(d), k1);
	const v = join(d, "versions/v001-x");
	const v0 = hashVersion(v);
	writeFileSync(join(v, "manifest.json"), '{"scores": []}\n');
	assert.equal(hashVersion(v), v0);
	writeFileSync(join(v, "rules/k.ts"), "r2\n");
	assert.notEqual(hashVersion(v), v0);
});

// ---------- parity with the reference on generated trees ----------

/** A small deterministic PRNG (mulberry32), so a failure reproduces. */
function rng(seed: number): () => number {
	let a = seed >>> 0;
	return () => {
		a = (a + 0x6d2b79f5) >>> 0;
		let t = a;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

// Names chosen to stress the order (`.` 0x2E before `/` 0x2F, upper before lower, multi-byte UTF-8, NFD) and the
// exclusions (`node_modules` at any depth; a near miss `node_modules2` is hashed; hidden files are hashed).
const NAMES = ["a", "a.md", "a-b", "A", "B.txt", "b", "z", "_u", ".hidden", "node_modules", "node_modules2", "café", "caféx", "日本", "ü", "Ω.ts", "x y", "0", "10", "9"];
const CONTENTS: (string | Buffer)[] = ["", "x", "line\r\n", "a\rb\r\n", "\r\n\r\n", "\r", "\n", "é\r\n", Buffer.from([0, 255, 13, 10, 13, 0]), "long ".repeat(500)];

const key = (rel: string): string => rel.normalize("NFC").toLowerCase();

function randomTree(seed: number, root: string, top: string[] = []): void {
	const r = rng(seed);
	const pick = <T>(xs: readonly T[]): T => xs[Math.floor(r() * xs.length)];
	const used = new Set<string>();
	const n = 3 + Math.floor(r() * 25);
	for (let i = 0; i < n; i++) {
		const depth = Math.floor(r() * 4);
		const parts = [...(top.length ? [pick(top)] : []), ...Array.from({ length: depth }, () => pick(NAMES)), pick(NAMES)];
		const rel = parts.join("/");
		const norm = key(rel);
		// skip paths that collide with an existing file or folder (a file where a folder is needed, NFC twins, or
		// names equal ignoring case, which a case-insensitive file system such as APFS treats as one)
		if ([...used].some((u) => u === norm || u.startsWith(norm + "/") || norm.startsWith(u + "/"))) continue;
		used.add(norm);
		mkdirSync(dirname(join(root, rel)), { recursive: true });
		writeFileSync(join(root, rel), pick(CONTENTS));
	}
	for (let i = 0; i < 3; i++) {
		const rel = [...(top.length ? [pick(top)] : []), pick(NAMES), `empty${i}`].join("/");
		if (![...used].some((u) => u === key(rel) || key(rel).startsWith(u + "/"))) mkdirSync(join(root, rel), { recursive: true });
	}
}

test("generated trees: hash tree, hash version and hash kernel equal the reference on every tree", () => {
	for (let seed = 1; seed <= 12; seed++) {
		const plain = join(tempDir("decorum-hash-gen-"), "t");
		randomTree(seed, plain);
		assertParity("tree", plain, `tree seed ${seed}`);
		const version = join(tempDir("decorum-hash-gen-"), "v");
		mkdirSync(version);
		randomTree(seed + 100, version, ["rulebook.yaml", "rules", "playbook", "team", "manifest.json", "notes", "node_modules"]);
		assertParity("version", version, `version seed ${seed}`);
		assertParity("tree", version, `tree of version seed ${seed}`);
		const decorum = join(tempDir("decorum-hash-gen-"), "decorum");
		mkdirSync(decorum);
		randomTree(seed + 200, decorum, ["kernel/src", "kernel/test", "kernel", "prompts", "evolver"]);
		assertParity("kernel", decorum, `kernel seed ${seed}`);
	}
});

test("a single file hashes under its base name (NFC), the same as the reference", () => {
	const d = writeTree(tempDir(), { "sub/café.txt": "a\r\nb", "sub/plain": "" });
	const h = assertParity("tree", join(d, "sub", "café.txt"));
	assert.equal(h, digestFiles(new Map([["café.txt", join(d, "sub", "café.txt")]])));
	assertParity("tree", join(d, "sub", "plain"));
	assertParity("tree", join(d, "sub") + "/", "folder with a trailing slash");
});

// ---------- errors: exit 2 in both, nothing on standard output ----------

function assertBoth2(cmd: Cmd, path: string, reason: RegExp): void {
	const want = reference(cmd, path);
	assert.equal(want.code, 2, `reference exits 2 on ${cmd} ${path}`);
	const r = cmd === "kernel" ? runHash(["kernel"], path) : runHash([cmd, path]);
	assert.equal(r.exitCode, 2, `${cmd} ${path}`);
	assert.equal(r.stdout, "");
	assert.match(r.stderr, reason);
}

test("a missing path exits 2; `version` and `kernel` need a folder; an absent entry contributes nothing", () => {
	const d = tempDir();
	for (const cmd of ["tree", "version", "kernel"] as const) assertBoth2(cmd, join(d, "missing"), /no such file or folder/);
	writeFileSync(join(d, "f"), "x");
	assertBoth2("version", join(d, "f"), /not a folder/);
	assertBoth2("kernel", join(d, "f"), /not a folder/);
	assertBoth2("tree", join(d, "f", "below"), /no such file or folder/);
	const v = writeTree(tempDir(), { "rules/a.ts": "a\n" }); // no rulebook.yaml, playbook/, team/
	assertParity("version", v);
});

test("symbolic links anywhere in the walk, including the path argument, exit 2; one inside node_modules is never read", () => {
	const d = writeTree(tempDir(), { "real/a.txt": "a\n", "v/rules/k.ts": "k\n", "v/rulebook.yaml": "x: 1\n" });
	symlinkSync(join(d, "real", "a.txt"), join(d, "real", "link.txt"));
	assertBoth2("tree", join(d, "real"), /symbolic link/);
	assertBoth2("tree", join(d, "real", "link.txt"), /symbolic link/);
	symlinkSync(join(d, "real"), join(d, "dirlink"));
	assertBoth2("tree", join(d, "dirlink"), /symbolic link/);
	assertBoth2("version", join(d, "dirlink"), /symbolic link/);
	symlinkSync(join(d, "real"), join(d, "v", "team"));
	assertBoth2("version", join(d, "v"), /symbolic link/);
	const dangling = writeTree(tempDir(), { "a.txt": "a" });
	symlinkSync(join(dangling, "nowhere"), join(dangling, "rules"));
	assertBoth2("version", dangling, /symbolic link/);
	const nm = writeTree(tempDir(), { "a.txt": "a", "node_modules/x.js": "x" });
	symlinkSync("/nowhere", join(nm, "node_modules", "broken"));
	mkdirSync(join(nm, "sub"));
	symlinkSync("/nowhere", join(nm, "sub", "node_modules"));
	assertParity("tree", nm, "links inside or named node_modules are skipped");
});

test("a FIFO (a non-regular file) exits 2", () => {
	const d = writeTree(tempDir(), { "a.txt": "a" });
	execFileSync("mkfifo", [join(d, "pipe")]);
	assertBoth2("tree", d, /not a regular file or folder/);
	assertBoth2("tree", join(d, "pipe"), /not a regular file or folder/);
});

test("a file name that is not valid UTF-8 exits 2", () => {
	assert.throws(() => nfcName(Buffer.from([0x61, 0xff, 0x62]), "x"), /not valid UTF-8/);
	assert.equal(nfcName(Buffer.from("café", "utf8"), "x"), "café");
	// Some file systems (APFS on macOS) refuse such a name; where one can be created, both implementations refuse it.
	const d = writeTree(tempDir(), { "a.txt": "a" });
	let created = true;
	try {
		writeFileSync(Buffer.from(`${d}/bad\xff`, "latin1"), "x");
	} catch {
		created = false;
	}
	if (created) assertBoth2("tree", d, /not valid UTF-8/);
	else assertParity("tree", d, "the refused name left the tree unchanged");
});

test("two names equal after NFC normalisation exit 2 (where the file system keeps both)", () => {
	const d = writeTree(tempDir(), { "café": "nfc" });
	writeFileSync(join(d, "café"), "nfd"); // normalisation-insensitive file systems (APFS) open the same file
	if (readdirSync(d).length === 2) assertBoth2("tree", d, /NFC/);
	else assertParity("tree", d, "one file under a normalisation-insensitive file system");
});
