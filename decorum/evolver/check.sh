#!/usr/bin/env bash
# check.sh: the check gate (P1 07 E-6, E-6a, E-7; P1 05 W6.3; contracts/cli.md section 3).
#
#   decorum/evolver/check.sh <version-dir> [--real-smoke] [--out <dir>] [--workspace]
#
# Steps 1 to 6 are static (all run, every finding reported); steps 7 to 11 are dynamic (run only when every static
# step passed; stop at the first failure). Each record is printed as `PASS <step>`, `FAIL <step>: <message>` or
# `SKIP <step>: <message>` when its step finishes, and the whole list is written once, atomically, to
# <out>/check-result.json (check-result.schema.json). Nothing is written inside the version folder; the gate writes
# only under the result folder and $TMPDIR, and its git commands are read-only and run with GIT_OPTIONAL_LOCKS=0.
#
# Exit: 0 no step failed; 1 a step failed; 2 usage or environment error (cli.md 3, exit codes).
#
# Every step is implemented. Steps 4 (rule source checks), 8, 9 and 10 call the kernel's half of the gate,
# `main.ts gate ...` (decorum/kernel/src/gate.ts); step 6 calls `main.ts rulebook check`; step 7 runs the rule tests
# contained (see the step 7 section); step 8 reads the corpus decorum/kernel/test/golden/corpus.jsonl (E-8); step 9
# runs the gate's scripted scenarios (kernel/src/gate_scenarios.ts) twice; step 10 runs `main.ts run --faux smoke`.
# Steps 7 (the fixtures' scripted rule tests), 9 and 10 need forum v2 (M4 stream C): before it, step 10 fails with
# code forum_not_v2 and says so.
#
# The program is the JavaScript after the marker line below, run by node (the kernel's runtime): the gate needs JSON,
# YAML (from the kernel's node_modules) and child processes with time limits. It lives in this file because
# check.sh is hash-locked and the proposer workspace holds no other gate file.
set -u
SELF="${BASH_SOURCE[0]}"
command -v node >/dev/null 2>&1 || { echo "check.sh: node is not on PATH" >&2; exit 2; }
PROGRAM="$(sed -n '/^#__CHECK_PROGRAM__$/,$p' "$SELF" | sed 1d)" || { echo "check.sh: cannot read $SELF" >&2; exit 2; }
exec node --input-type=module --eval "$PROGRAM" -- "$SELF" "$@"
exit 2
#__CHECK_PROGRAM__
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

// ------------------------------------------------------------------------------------------------------------------
// Constants of the contract
// ------------------------------------------------------------------------------------------------------------------

const USAGE = "usage: decorum/evolver/check.sh <version-dir> [--real-smoke] [--out <dir>] [--workspace]";
/** The hash-locked paths (cli.md 3.3; kernel.lock `paths`), in the frozen order. */
const LOCKED_PATHS = [
	"decorum/kernel",
	"decorum/prompts",
	"decorum/evolver/contracts",
	"decorum/evolver/check.sh",
	"decorum/evolver/new_version.sh",
	"decorum/evolver/lock_kernel.sh",
	"decorum/evolver/generate.sh",
];
/** The kernel.lock tooling: absent from the proposer workspace, so not compared under --workspace (cli.md 3.4). */
const LOCK_TOOLING = ["decorum/evolver/lock_kernel.sh", "decorum/evolver/generate.sh"];
/** Where lock_kernel.sh keeps the root's frozen copy (manifest.json, rulebook.yaml, rules/, playbook/, team/): step 3
 * compares the root's frozen content with it; step 9 runs it as the root's run A. */
const ROOT_FROZEN_COPY = "decorum/kernel/test/golden/v000-base-frozen";
/** Step 3 outside_change ignores these (cli.md 3.1 step 3): folders (trailing /) and files, relative to the tree. */
const OUTSIDE_IGNORED_FOLDERS = [
	"decorum/evolver/hook-requests/",
	"decorum/evolver/guides/",
	"decorum/evolver/reference/",
	"decorum/evolver/loop/",
	"decorum/evolver/results/",
	"decorum/evolver/runs/",
	"decorum/evolver/splits/",
];
const OUTSIDE_IGNORED_FILES = ["decorum/evolver/evaluate.sh", "decorum/evolver/collect.py"];
const VERSION_NAME = /^(v[0-9]{3}-[a-z0-9-]+|c-[a-z0-9-]+)$/;
const SHA256 = /^[0-9a-f]{64}$/;
const ROOT_NAME = "v000-base";
/** Per-step time limits in seconds (cli.md 3.1). Step 11's is the trial's wall clock plus 10 minutes (set from the
 * version's rulebook before step 11 runs). */
const LIMITS = {
	manifest: 120, kernel_hash: 120, frozen_content: 120, outside_change: 120, static_checks: 120, type_check: 120,
	rulebook_check: 120, rule_tests: 120, default_check: 120, base_equivalence: 300, smoke: 300, real_smoke: 600,
};
/** Compiler options of step 5, exactly (cli.md 3.1 step 5); --typeRoots is added with the node_modules folder. */
const TSC_OPTIONS = [
	"--strict", "--target", "es2024", "--module", "preserve", "--moduleResolution", "bundler",
	"--allowImportingTsExtensions", "--verbatimModuleSyntax", "--erasableSyntaxOnly", "--skipLibCheck", "--noEmit",
	"--types", "node",
];

// ------------------------------------------------------------------------------------------------------------------
// Process helpers
// ------------------------------------------------------------------------------------------------------------------

const [SELF, ...ARGS] = process.argv.slice(1);
/** The tree root: two levels above decorum/evolver/check.sh, from this file's own path (cli.md 1.2). */
const ROOT = path.resolve(fs.realpathSync(path.dirname(SELF)), "..", "..");
const say = (text) => process.stderr.write(`check.sh: ${text}\n`);
let SCRATCH = null;
/** Adds the owner's write permission to every folder and file under `dir` (copies of a read-only tree keep its modes). */
function makeWritable(dir) {
	const visit = (p) => {
		const st = fs.lstatSync(p);
		if (st.isSymbolicLink()) return;
		fs.chmodSync(p, (st.mode & 0o7777) | (st.isDirectory() ? 0o700 : 0o600));
		if (st.isDirectory()) for (const n of fs.readdirSync(p)) visit(path.join(p, n));
	};
	try {
		visit(dir);
	} catch {}
}
process.on("exit", () => {
	if (!SCRATCH) return;
	try {
		fs.rmSync(SCRATCH, { recursive: true, force: true });
	} catch {
		makeWritable(SCRATCH);
		fs.rmSync(SCRATCH, { recursive: true, force: true });
	}
});
function usageError(text) {
	say(text);
	process.stderr.write(`${USAGE}\n`);
	process.exit(2);
}
function envError(text) {
	say(text);
	process.exit(2);
}

class StepTimeout extends Error {}
/** Thrown inside a step for a problem that ends the step with one fail record. */
class StepFailure extends Error {
	constructor(finding) {
		super(finding.message);
		this.finding = finding;
	}
}

/**
 * Run a command synchronously with the step's remaining time as its limit. The child is killed (SIGKILL) at the
 * deadline and the step then fails with code step_timeout. stdin is closed; output is captured as UTF-8.
 */
/** The environment of every child: its temporary files go to the gate's own scratch folder (removed at exit). */
const childEnv = (extra = {}) => ({ ...process.env, ...(SCRATCH ? { TMPDIR: SCRATCH } : {}), ...extra });

function run(cmd, args, { deadline, cwd = ROOT, env = childEnv() } = {}) {
	const remaining = deadline === undefined ? undefined : Math.max(1, deadline - Date.now());
	const r = spawnSync(cmd, args, {
		cwd,
		env,
		encoding: "utf8",
		stdio: ["ignore", "pipe", "pipe"],
		timeout: remaining,
		killSignal: "SIGKILL",
		maxBuffer: 64 * 1024 * 1024,
	});
	if (r.error && r.error.code === "ETIMEDOUT") throw new StepTimeout(`${path.basename(cmd)} ${args[0] ?? ""}`);
	if (r.error) return { status: -1, stdout: "", stderr: String(r.error.message) };
	return { status: r.status ?? -1, stdout: r.stdout ?? "", stderr: r.stderr ?? "" };
}

/** Read-only git in the tree; never takes a lock (cli.md 3.6). Not called at all under --workspace. */
function git(args, deadline) {
	return run("git", ["-C", ROOT, ...args], { deadline, env: childEnv({ GIT_OPTIONAL_LOCKS: "0" }) });
}

/**
 * The one place the gate invokes the kernel CLI (cli.md section 4): `main.ts hash kernel | version <dir> | tree <path>`
 * (main.ts loads no npm package for `hash`, so it runs in a tree without node_modules).
 * Returns { sha } or { error }.
 */
function kernelHash(args, deadline) {
	const r = run(process.execPath, [path.join(ROOT, "decorum/kernel/src/main.ts"), "hash", ...args], { deadline });
	if (r.status === 0 && /^[0-9a-f]{64}\n$/.test(r.stdout)) return { sha: r.stdout.trim() };
	return { error: (r.stderr.trim() || `exit ${r.status}`).replace(/^hash: /, "") };
}

let kernelModules = null;
/** The kernel's own manifest and registry modules (pure functions; no npm import), loaded once. */
async function kernel() {
	if (kernelModules === null) {
		const src = path.join(ROOT, "decorum/kernel/src");
		kernelModules = {
			manifest: await import(pathToFileURL(path.join(src, "manifest.ts")).href),
			registry: await import(pathToFileURL(path.join(src, "registry.ts")).href),
		};
	}
	return kernelModules;
}

// ------------------------------------------------------------------------------------------------------------------
// Small file helpers
// ------------------------------------------------------------------------------------------------------------------

const isObject = (x) => typeof x === "object" && x !== null && !Array.isArray(x);
const within = (child, parent) => child === parent || child.startsWith(parent + path.sep);
const posix = (p) => p.split(path.sep).join("/");
function lstatOrNull(p) {
	try {
		return fs.lstatSync(p);
	} catch {
		return null;
	}
}
const isDir = (p) => lstatOrNull(p)?.isDirectory() === true;
const isFile = (p) => lstatOrNull(p)?.isFile() === true;

/** Canonical JSON (sorted object keys) for comparing parsed YAML values. */
function canonical(x) {
	if (Array.isArray(x)) return `[${x.map(canonical).join(",")}]`;
	if (isObject(x)) return `{${Object.keys(x).sort().map((k) => `${JSON.stringify(k)}:${canonical(x[k])}`).join(",")}}`;
	return JSON.stringify(x === undefined ? null : x);
}

/**
 * Every entry under `dir` as relative POSIX path -> kind ("file", "link", "other"); folders are walked, not listed.
 * A missing `dir` gives an empty map. Links are never followed.
 */
function walk(dir) {
	const out = new Map();
	const visit = (abs, rel) => {
		for (const name of fs.readdirSync(abs).sort()) {
			const a = path.join(abs, name);
			const r = rel ? `${rel}/${name}` : name;
			const st = fs.lstatSync(a);
			if (st.isDirectory()) visit(a, r);
			else out.set(r, st.isFile() ? "file" : st.isSymbolicLink() ? "link" : "other");
		}
	};
	if (isDir(dir)) visit(dir, "");
	return out;
}

let yamlModule = null;
function parseYaml(text) {
	if (yamlModule === null) yamlModule = createRequire(path.join(NODE_MODULES, "check.cjs"))(path.join(NODE_MODULES, "yaml"));
	return yamlModule.parse(text);
}

// ------------------------------------------------------------------------------------------------------------------
// Arguments (cli.md 1.2 and 3)
// ------------------------------------------------------------------------------------------------------------------

const opts = { realSmoke: false, workspace: false, out: null };
const positional = [];
for (let i = 0; i < ARGS.length; i++) {
	const a = ARGS[i];
	if (a === "--real-smoke" || a === "--workspace") {
		const k = a === "--real-smoke" ? "realSmoke" : "workspace";
		if (opts[k]) usageError(`${a} given twice`);
		opts[k] = true;
	} else if (a === "--out") {
		if (opts.out !== null) usageError("--out given twice");
		if (i + 1 >= ARGS.length) usageError("--out needs a value");
		opts.out = ARGS[++i];
		if (opts.out === "") usageError("--out is empty");
	} else if (a.length > 1 && a.startsWith("-")) {
		usageError(`unknown flag ${a}`);
	} else {
		positional.push(a);
	}
}
if (positional.length !== 1) usageError(`expected one <version-dir>, got ${positional.length}`);
if (opts.workspace && opts.out === null) usageError("--workspace requires --out");
if (opts.workspace && opts.realSmoke) usageError("--real-smoke cannot be used with --workspace");

/** An absolute path with every existing leading part resolved to its real path (macOS: /var is /private/var). */
function realish(p) {
	const abs = path.resolve(p);
	let head = abs;
	const tail = [];
	while (true) {
		try {
			return path.join(fs.realpathSync(head), ...tail);
		} catch {
			const up = path.dirname(head);
			if (up === head) return abs;
			tail.unshift(path.basename(head));
			head = up;
		}
	}
}
let VERSION_DIR = realish(positional[0]);
/** The version name (cli.md 1.2): manifest `name`, else the folder's base name; only a safe name names a folder. */
function versionName() {
	try {
		const file = path.join(VERSION_DIR, "manifest.json");
		const m = isFile(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : null;
		if (typeof m?.name === "string" && VERSION_NAME.test(m.name)) return m.name;
	} catch {}
	const base = path.basename(VERSION_DIR);
	return /^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(base) ? base : "unnamed";
}
const NAME = versionName();
const OUT_DIR = opts.out !== null ? realish(opts.out) : path.join(ROOT, "decorum/evolver/results", NAME);
const RESULT_FILE = path.join(OUT_DIR, "check-result.json");
// Once the arguments are valid, an earlier result is removed, so a run that exits 2 leaves none (cli.md 3.2).
try {
	fs.rmSync(RESULT_FILE, { force: true });
} catch (e) {
	envError(`cannot remove the earlier ${RESULT_FILE}: ${e.message}`);
}

// ------------------------------------------------------------------------------------------------------------------
// Environment (exit 2, cli.md 3 exit codes)
// ------------------------------------------------------------------------------------------------------------------

const vst = lstatOrNull(VERSION_DIR);
if (!vst || !vst.isDirectory()) envError(`<version-dir> ${positional[0]} is not a directory`);
VERSION_DIR = fs.realpathSync(VERSION_DIR);

const LOCK_FILE = path.join(ROOT, "decorum/evolver/kernel.lock");
/** kernel.lock in the frozen format (layouts.md section 5), or exit 2 naming the file. */
function readLock() {
	let text;
	try {
		text = fs.readFileSync(LOCK_FILE, "utf8");
	} catch (e) {
		envError(`kernel.lock is missing or unreadable: ${LOCK_FILE} (${e.code ?? e.message})`);
	}
	const bad = (why) => envError(`kernel.lock is not in the frozen format (layouts.md section 5): ${LOCK_FILE}: ${why}`);
	let lock;
	try {
		lock = JSON.parse(text);
	} catch (e) {
		bad(`not JSON (${e.message})`);
	}
	if (!isObject(lock)) bad("not a JSON object");
	const members = ["schema_version", "api_version", "kernel_sha256", "commit", "locked_at", "paths"];
	for (const k of members) if (!(k in lock)) bad(`missing "${k}"`);
	for (const k of Object.keys(lock)) if (!members.includes(k)) bad(`unknown member "${k}"`);
	if (lock.schema_version !== 1) bad("schema_version must be 1");
	if (!Number.isInteger(lock.api_version) || lock.api_version < 1) bad("api_version must be an integer >= 1");
	if (typeof lock.kernel_sha256 !== "string" || !SHA256.test(lock.kernel_sha256)) bad("kernel_sha256 must be 64 lowercase hex");
	if (typeof lock.commit !== "string" || !/^[0-9a-f]{40}$/.test(lock.commit)) bad("commit must be 40 lowercase hex");
	if (typeof lock.locked_at !== "string" || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$/.test(lock.locked_at))
		bad("locked_at must be ISO 8601 UTC with Z");
	if (!isObject(lock.paths)) bad("paths must be an object");
	for (const p of LOCKED_PATHS) if (typeof lock.paths[p] !== "string" || !SHA256.test(lock.paths[p])) bad(`paths["${p}"] must be 64 lowercase hex`);
	for (const p of Object.keys(lock.paths)) if (!LOCKED_PATHS.includes(p)) bad(`paths has the unknown key "${p}"`);
	return lock;
}
const LOCK = readLock();

const BASE_DIR = path.join(ROOT, "decorum/versions", ROOT_NAME);
if (!isDir(BASE_DIR)) envError(`v000-base is missing: ${BASE_DIR}`);

/** node_modules: the tree's own decorum/kernel/node_modules wins; else DECORUM_NODE_MODULES (cli.md 3). */
function findNodeModules() {
	const own = path.join(ROOT, "decorum/kernel/node_modules");
	try {
		if (fs.statSync(own).isDirectory()) return fs.realpathSync(own);
	} catch {}
	const given = process.env.DECORUM_NODE_MODULES;
	if (given) {
		try {
			if (fs.statSync(given).isDirectory()) return fs.realpathSync(given);
		} catch {}
		envError(`no node_modules: the tree has no decorum/kernel/node_modules and DECORUM_NODE_MODULES (${given}) is not a folder`);
	}
	envError("no node_modules: the tree has no decorum/kernel/node_modules and DECORUM_NODE_MODULES is not set");
}
const NODE_MODULES = findNodeModules();

const TMP_BASE = process.env.TMPDIR || os.tmpdir();
try {
	SCRATCH = fs.mkdtempSync(path.join(TMP_BASE, "decorum-check-"));
} catch (e) {
	envError(`$TMPDIR is not writable: ${TMP_BASE} (${e.code ?? e.message})`);
}

if (!opts.workspace) {
	const r = git(["rev-parse", "--show-toplevel"]);
	let top = null;
	try {
		top = r.status === 0 ? fs.realpathSync(r.stdout.trim()) : null;
	} catch {}
	if (top !== ROOT) envError(`${ROOT} is not a git checkout (run with --workspace in an exported copy): ${r.stderr.trim() || `top level ${top}`}`);
}

// ------------------------------------------------------------------------------------------------------------------
// Records and output (cli.md 3.1, 3.2)
// ------------------------------------------------------------------------------------------------------------------

const records = [];
/** A finding: { message, code, file, line, key } (all optional but message). */
function record(step, status, finding, seconds) {
	const r = {
		step,
		status,
		code: status === "pass" ? null : finding?.code ?? null,
		message: finding?.message ?? null,
		file: finding?.file ?? null,
		line: finding?.line ?? null,
		key: finding?.key ?? null,
		seconds: Math.round(seconds * 100) / 100,
	};
	records.push(r);
	const tag = status.toUpperCase();
	process.stdout.write(status === "pass" ? `${tag} ${step}\n` : `${tag} ${step}: ${r.message.replace(/\n/g, " ")}\n`);
	return r;
}

/**
 * Run one step under its time limit. `fn(deadline)` returns a list of fail findings (empty: pass),
 * { pass: message } for a pass that carries a message, or { skip: { code, message } } for a step that decided not to
 * run (step 9, code rule_removed). Returns true when the step failed.
 */
async function runStep(step, fn) {
	const t0 = Date.now();
	const deadline = t0 + LIMITS[step] * 1000;
	let findings;
	try {
		findings = await fn(deadline);
	} catch (e) {
		if (e instanceof StepTimeout) findings = [{ code: "step_timeout", message: `exceeded its time limit of ${LIMITS[step]} s (${e.message})` }];
		else if (e instanceof StepFailure) findings = [e.finding];
		else findings = [{ code: "internal_error", message: `the gate crashed in this step: ${e?.stack ?? e}` }];
	}
	const seconds = (Date.now() - t0) / 1000;
	if (Array.isArray(findings) && findings.length === 0 && seconds > LIMITS[step])
		findings = [{ code: "step_timeout", message: `exceeded its time limit of ${LIMITS[step]} s` }];
	if (Array.isArray(findings) && findings.length > 0) {
		for (const f of findings) record(step, "fail", f, seconds);
		return true;
	}
	if (findings?.skip) {
		record(step, "skip", findings.skip, seconds);
		return false;
	}
	record(step, "pass", { message: findings?.pass ?? null }, seconds);
	if (findings?.pass) say(`${step}: ${findings.pass}`);
	return false;
}

function skip(step, code, message) {
	record(step, "skip", { code, message }, 0);
}

/** A file path for a record: relative to the version folder when inside it, otherwise relative to the tree root. */
function recordPath(abs) {
	if (within(abs, VERSION_DIR)) return posix(path.relative(VERSION_DIR, abs));
	if (within(abs, ROOT)) return posix(path.relative(ROOT, abs));
	return abs;
}

// ------------------------------------------------------------------------------------------------------------------
// Shared state: the manifest and the parent
// ------------------------------------------------------------------------------------------------------------------

/** The parsed manifest when it is valid (step 1 decides), else null. */
let MANIFEST = null;
let MANIFEST_VALID = false;

/** The parent's folder (cli.md 3.5): a sibling of the version folder first, then decorum/versions/ of the tree. */
function findParent(name) {
	if (typeof name !== "string" || !VERSION_NAME.test(name)) return { error: `parent ${JSON.stringify(name)} is not a version name` };
	const tried = [];
	if (name !== ROOT_NAME) {
		const sibling = path.join(path.dirname(VERSION_DIR), name);
		tried.push(sibling);
		if (sibling !== VERSION_DIR && isDir(sibling)) return { dir: sibling };
	}
	const inTree = path.join(ROOT, "decorum/versions", name);
	if (!tried.includes(inTree)) tried.push(inTree);
	if (inTree !== VERSION_DIR && isDir(inTree)) return { dir: inTree };
	return { error: `parent ${name} not found (looked in ${tried.map(recordPath).join(" and ")})` };
}

const isRootVersion = () => MANIFEST !== null && MANIFEST.name === ROOT_NAME;

/** The folder step 3 and step 4 compare with: the parent, or for the root the copy lock_kernel.sh recorded. */
function comparisonBase() {
	if (!MANIFEST_VALID) return { error: { code: "manifest_invalid", message: "not compared: manifest.json is not valid (see step manifest)", file: "manifest.json" } };
	if (isRootVersion()) {
		const copy = path.join(ROOT, ROOT_FROZEN_COPY);
		if (!isDir(copy)) return { error: { code: "frozen_copy_missing", message: `the root's frozen copy recorded by lock_kernel.sh is missing: ${ROOT_FROZEN_COPY}`, file: ROOT_FROZEN_COPY } };
		return { dir: copy, root: true };
	}
	const p = findParent(MANIFEST.parent);
	if (p.error) return { error: { code: "parent", message: p.error, file: "manifest.json" } };
	return { dir: p.dir, root: false };
}

function readRulebook(dir, who) {
	const file = path.join(dir, "rulebook.yaml");
	if (!isFile(file)) throw new StepFailure({ code: "rulebook_invalid", message: `${who} has no rulebook.yaml`, file: recordPath(file) });
	try {
		const data = parseYaml(fs.readFileSync(file, "utf8"));
		if (!isObject(data)) throw new Error("not a YAML mapping");
		return data;
	} catch (e) {
		throw new StepFailure({ code: "rulebook_invalid", message: `${recordPath(file)} does not parse: ${e.message}`, file: recordPath(file) });
	}
}

// ------------------------------------------------------------------------------------------------------------------
// Step 1: manifest
// ------------------------------------------------------------------------------------------------------------------

async function stepManifest(deadline) {
	const file = path.join(VERSION_DIR, "manifest.json");
	let value;
	try {
		if (!isFile(file)) throw new Error("missing or not a regular file");
		value = JSON.parse(fs.readFileSync(file, "utf8"));
	} catch (e) {
		return [{ code: "manifest_invalid", message: `manifest.json does not parse: ${e.message}`, file: "manifest.json" }];
	}
	const { manifest: km } = await kernel();
	const findings = [];
	let problems = km.manifestProblems(value);
	// P1 06 section 7: a non-root version with parent null fails with code `parent`, not as a schema problem.
	if (isObject(value) && value.name !== ROOT_NAME && value.parent === null) {
		findings.push({ code: "parent", message: `manifest.json: parent is null, but only ${ROOT_NAME} (the root) has no parent`, file: "manifest.json" });
		problems = problems.filter((p) => !/^manifest\.(parent|parent_sha256):/.test(p));
	}
	for (const p of problems) findings.push({ code: "manifest_invalid", message: `manifest.json: ${p}`, file: "manifest.json" });
	if (findings.length) return findings;
	MANIFEST = value;
	MANIFEST_VALID = true;
	if (!km.SUPPORTED_API_VERSIONS.includes(value.api_version))
		findings.push({ code: "api_version", message: `api_version ${value.api_version} is not supported by this kernel (${km.SUPPORTED_API_VERSIONS.join(", ")})`, file: "manifest.json" });
	if (value.kernel_sha256 !== LOCK.kernel_sha256)
		findings.push({ code: "kernel_hash", message: `kernel_sha256 ${value.kernel_sha256.slice(0, 12)} is not the locked kernel ${LOCK.kernel_sha256.slice(0, 12)} (kernel.lock)`, file: "manifest.json" });
	if (value.name !== ROOT_NAME) {
		const p = findParent(value.parent);
		if (p.error) findings.push({ code: "parent", message: p.error, file: "manifest.json" });
		else {
			const h = kernelHash(["version", p.dir], deadline);
			if (h.error) findings.push({ code: "parent", message: `hash version of the parent ${recordPath(p.dir)} failed: ${h.error}`, file: "manifest.json" });
			else if (h.sha !== value.parent_sha256)
				findings.push({ code: "parent", message: `parent_sha256 ${value.parent_sha256.slice(0, 12)} does not match hash version ${h.sha.slice(0, 12)} of the parent ${recordPath(p.dir)}`, file: "manifest.json" });
		}
	}
	return findings;
}

// ------------------------------------------------------------------------------------------------------------------
// Step 2: kernel hash
// ------------------------------------------------------------------------------------------------------------------

/** The first file (git's order) of `names` under the hash-locked path `p`. */
const firstUnder = (names, p) => names.find((n) => n === p || n.startsWith(p + "/")) ?? null;

async function stepKernelHash(deadline) {
	const paths = opts.workspace ? LOCKED_PATHS.filter((p) => !LOCK_TOOLING.includes(p)) : LOCKED_PATHS;
	/** Hash-locked path -> the first differing file (or the path itself), in LOCKED_PATHS order. */
	const changed = new Map();
	const problems = [];
	for (const p of paths) {
		const h = kernelHash(["tree", path.join(ROOT, p)], deadline);
		if (h.error) problems.push({ code: "kernel_changed", message: `${p}: cannot be hashed: ${h.error}`, file: p });
		else if (h.sha !== LOCK.paths[p]) changed.set(p, p);
	}
	const k = kernelHash(["kernel"], deadline);
	const kernelDiffers = k.error ? `hash kernel failed: ${k.error}` : k.sha !== LOCK.kernel_sha256 ? `hash kernel ${k.sha.slice(0, 12)} is not the locked kernel_sha256 ${LOCK.kernel_sha256.slice(0, 12)}` : null;
	let note = opts.workspace ? "hashes only (--workspace): no git command; lock_kernel.sh and generate.sh are not compared" : null;
	if (!opts.workspace) {
		// A kernel edit committed together with a new lock is caught by diffing against the lock commit (cli.md 3.1 step 2).
		const reachable = git(["cat-file", "-e", `${LOCK.commit}^{commit}`], deadline).status === 0;
		if (!reachable) note = `the lock commit ${LOCK.commit.slice(0, 12)} is not reachable in this checkout; the git diff part was not run`;
		else {
			const d = git(["diff", "--quiet", LOCK.commit, "--", ...LOCKED_PATHS], deadline);
			if (d.status === 1) {
				const names = git(["-c", "core.quotepath=off", "diff", "--name-only", LOCK.commit, "--", ...LOCKED_PATHS], deadline).stdout.split("\n").filter(Boolean);
				for (const p of LOCKED_PATHS) {
					const f = firstUnder(names, p);
					if (f) changed.set(p, f);
				}
			} else if (d.status !== 0) problems.push({ code: "kernel_changed", message: `git diff against the lock commit failed: ${d.stderr.trim()}` });
			// A path whose hash differs but whose tracked files equal the lock commit holds an untracked or ignored file.
			for (const [p, f] of changed) {
				if (f !== p) continue;
				const s = git(["status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored", "--no-renames", "--", p], deadline);
				const entries = s.stdout.split("\0").filter(Boolean).map((e) => e.slice(3)).filter((n) => !`/${n}/`.includes("/node_modules/"));
				if (entries.length) changed.set(p, entries[0].replace(/\/$/, ""));
			}
		}
	}
	const findings = [...problems];
	const ordered = LOCKED_PATHS.filter((p) => changed.has(p));
	for (const p of ordered) {
		const f = changed.get(p);
		findings.push({ code: "kernel_changed", message: f === p ? `${p} differs from kernel.lock` : `${p} differs from the lock: ${f}`, file: f });
	}
	if (kernelDiffers) findings.push({ code: "kernel_changed", message: kernelDiffers, file: ordered.length ? changed.get(ordered[0]) : null });
	return findings.length ? findings : { pass: note };
}

// ------------------------------------------------------------------------------------------------------------------
// Step 3: frozen content, outside change
// ------------------------------------------------------------------------------------------------------------------

async function stepFrozenContent() {
	const base = comparisonBase();
	if (base.error) return [base.error];
	const who = base.root ? `the root's frozen copy (${ROOT_FROZEN_COPY})` : `the parent ${MANIFEST.parent}`;
	const findings = [];
	const mine = readRulebook(VERSION_DIR, "the version");
	const theirs = readRulebook(base.dir, who);
	for (const key of ["limits", "norms"])
		if (canonical(mine[key]) !== canonical(theirs[key]))
			findings.push({ code: "frozen_changed", message: `rulebook.yaml: ${key} differs from ${who} (frozen in phase 1, E-2)`, file: "rulebook.yaml", key });
	for (const sub of ["playbook", "team"]) {
		const a = walk(path.join(VERSION_DIR, sub));
		const b = walk(path.join(base.dir, sub));
		for (const rel of [...new Set([...a.keys(), ...b.keys()])].sort()) {
			const file = `${sub}/${rel}`;
			const ka = a.get(rel);
			const kb = b.get(rel);
			let why = null;
			if (ka === undefined) why = `is missing (${who} has it)`;
			else if (kb === undefined) why = `is new (${who} has no such file)`;
			else if (ka !== "file") why = "is not a regular file";
			else if (kb !== "file" || !fs.readFileSync(path.join(VERSION_DIR, file)).equals(fs.readFileSync(path.join(base.dir, file)))) why = "differs";
			if (why) findings.push({ code: "frozen_changed", message: `${file} ${why}${why === "differs" ? ` from ${who}` : ""} (frozen in phase 1, E-2)`, file });
		}
	}
	return findings;
}

async function stepOutsideChange(deadline) {
	const s = git(["status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"], deadline);
	if (s.status !== 0) return [{ code: "outside_change", message: `git status failed: ${s.stderr.trim()}` }];
	// The version folder, the result folder and the scratch folder are never outside changes, wherever they lie.
	const own = [VERSION_DIR, OUT_DIR, fs.realpathSync(TMP_BASE)].filter((d) => within(d, ROOT) && d !== ROOT).map((d) => posix(path.relative(ROOT, d)));
	const ignored = (p) =>
		own.some((d) => p === d || p.startsWith(d + "/")) ||
		/^decorum\/versions\/[^/]+\//.test(p) ||
		OUTSIDE_IGNORED_FOLDERS.some((d) => p.startsWith(d)) ||
		OUTSIDE_IGNORED_FILES.includes(p);
	const findings = [];
	for (const entry of s.stdout.split("\0").filter(Boolean)) {
		const xy = entry.slice(0, 2);
		const p = entry.slice(3);
		if (ignored(p)) continue;
		const what = xy === "??" ? "untracked" : xy.includes("D") ? "deleted" : xy[0] !== " " ? "staged" : "modified";
		findings.push({ code: "outside_change", message: `${p}: uncommitted change outside the version folder (${what}, git status '${xy}')`, file: p });
	}
	return findings;
}

// ------------------------------------------------------------------------------------------------------------------
// Step 4: static checks (structure part; the rule source checks are PENDING below)
// ------------------------------------------------------------------------------------------------------------------

async function stepStaticChecks(deadline) {
	const { manifest: km, registry } = await kernel();
	const findings = [];
	// The five V-1 entries and no other (layouts.md 1.1).
	const kindOf = (st) => (st.isSymbolicLink() ? "link" : st.isFile() ? "file" : st.isDirectory() ? "folder" : "other");
	const entries = fs.readdirSync(VERSION_DIR).map((name) => ({ name, kind: kindOf(fs.lstatSync(path.join(VERSION_DIR, name))) }));
	for (const p of km.versionEntryProblems(entries)) findings.push({ code: "entry", message: `version folder: ${p}`, file: p.match(/^(?:missing |unknown entry )?(\S+)/)?.[1] ?? null });
	// No symbolic link or special file anywhere (layouts.md 1.1, 4.2).
	for (const sub of ["rules", "playbook", "team"])
		for (const [rel, kind] of walk(path.join(VERSION_DIR, sub)))
			if (kind !== "file") findings.push({ code: "entry", message: `${sub}/${rel} is a ${kind === "link" ? "symbolic link" : "special file"}`, file: `${sub}/${rel}` });
	// rules/: only <key>.ts and <key>.test.ts, directly inside, each with its sibling (layouts.md 1.3).
	const rulesDir = path.join(VERSION_DIR, "rules");
	const keys = new Set();
	const tests = new Set();
	if (isDir(rulesDir)) {
		for (const name of fs.readdirSync(rulesDir).sort()) {
			const st = fs.lstatSync(path.join(rulesDir, name));
			const m = name.match(/^(.+?)(\.test)?\.ts$/);
			if (!st.isFile()) {
				if (st.isDirectory()) findings.push({ code: "file_name", message: `rules/${name}: rules/ holds no folders`, file: `rules/${name}` });
				continue;
			}
			if (!m || !registry.RULE_KEY_PATTERN.test(m[1])) {
				findings.push({ code: "file_name", message: `rules/${name}: a rule file is named <key>.ts or <key>.test.ts with a valid rule key`, file: `rules/${name}` });
				continue;
			}
			(m[2] ? tests : keys).add(m[1]);
		}
	}
	for (const k of [...keys].sort()) if (!tests.has(k)) findings.push({ code: "no_test", message: `rules/${k}.ts has no sibling test file rules/${k}.test.ts (R-15)`, file: `rules/${k}.ts`, key: k });
	for (const k of [...tests].sort()) if (!keys.has(k)) findings.push({ code: "no_rule", message: `rules/${k}.test.ts has no rule file rules/${k}.ts`, file: `rules/${k}.test.ts`, key: k });
	findings.push(...unlistedChanges());
	// The rule source checks, by the kernel's own loader; a file_name already reported above is not repeated.
	const seen = new Set(findings.map((f) => `${f.code}\0${f.file}`));
	for (const f of ruleSourceChecks(deadline)) if (!seen.has(`${f.code}\0${f.file}`)) findings.push(f);
	return findings;
}

/** E-4: `changes` covers every difference of rules/ and rulebook.yaml from the parent. The root has no parent. */
function unlistedChanges() {
	if (!MANIFEST_VALID || isRootVersion()) return [];
	const p = findParent(MANIFEST.parent);
	if (p.error) return []; // reported by step 1
	const listed = new Set(MANIFEST.changes.map((c) => `${c.component}\0${c.key}`));
	const findings = [];
	const need = (component, key, file, what) => {
		if (!listed.has(`${component}\0${key}`))
			findings.push({ code: "unlisted_change", message: `${what} but manifest.json changes has no entry { component: "${component}", key: "${key}" } (E-4)`, file, key });
	};
	// Rule files: a key whose .ts or .test.ts was added, removed or changed needs a `rule` entry.
	const mine = walk(path.join(VERSION_DIR, "rules"));
	const theirs = walk(path.join(p.dir, "rules"));
	const changedKeys = new Map();
	for (const rel of [...new Set([...mine.keys(), ...theirs.keys()])].sort()) {
		const m = rel.match(/^([^/]+?)(\.test)?\.ts$/);
		if (!m) continue;
		const a = path.join(VERSION_DIR, "rules", rel);
		const b = path.join(p.dir, "rules", rel);
		const same = mine.get(rel) === "file" && theirs.get(rel) === "file" && fs.readFileSync(a).equals(fs.readFileSync(b));
		if (!same && !changedKeys.has(m[1])) changedKeys.set(m[1], !theirs.has(rel) ? "added" : !mine.has(rel) ? "removed" : "changed");
	}
	for (const [key, how] of changedKeys) need("rule", key, `rules/${key}.ts`, `rule ${key}: a rule file was ${how}`);
	// rulebook.yaml: forum values and thread types (limits and norms are step 3's).
	let a, b;
	try {
		if (!isFile(path.join(VERSION_DIR, "rulebook.yaml")) || !isFile(path.join(p.dir, "rulebook.yaml"))) throw new Error("no rulebook.yaml");
		a = parseYaml(fs.readFileSync(path.join(VERSION_DIR, "rulebook.yaml"), "utf8"));
		b = parseYaml(fs.readFileSync(path.join(p.dir, "rulebook.yaml"), "utf8"));
	} catch {
		return findings; // a rulebook that does not parse is reported by step 3 (and step 6)
	}
	const section = (x, k) => (isObject(x) && isObject(x[k]) ? x[k] : {});
	const fa = section(a, "forum");
	const fb = section(b, "forum");
	for (const k of [...new Set([...Object.keys(fa), ...Object.keys(fb)])].sort())
		if (canonical(fa[k]) !== canonical(fb[k])) need("rulebook", k, "rulebook.yaml", `rulebook.yaml forum.${k} ${!(k in fb) ? "was added" : !(k in fa) ? "was removed" : "changed"}`);
	const ta = section(a, "thread_types");
	const tb = section(b, "thread_types");
	for (const t of [...new Set([...Object.keys(ta), ...Object.keys(tb)])].sort()) {
		if (!(t in ta) || !(t in tb)) {
			need("thread_type", t, "rulebook.yaml", `rulebook.yaml thread type ${t} was ${t in ta ? "added" : "removed"}`);
			continue;
		}
		const va = isObject(ta[t]) ? ta[t] : {};
		const vb = isObject(tb[t]) ? tb[t] : {};
		for (const k of [...new Set([...Object.keys(va), ...Object.keys(vb)])].sort()) {
			if (canonical(va[k]) === canonical(vb[k])) continue;
			if (["description", "auto_open", "auto_join"].includes(k)) need("thread_type", t, "rulebook.yaml", `rulebook.yaml thread_types.${t}.${k} changed`);
			else need("rulebook", k, "rulebook.yaml", `rulebook.yaml thread_types.${t}.${k} changed`);
		}
	}
	return findings;
}

// ------------------------------------------------------------------------------------------------------------------
// Step 5: type check
// ------------------------------------------------------------------------------------------------------------------

async function stepTypeCheck(deadline) {
	const rulesDir = path.join(VERSION_DIR, "rules");
	const ruleFiles = isDir(rulesDir) ? fs.readdirSync(rulesDir).filter((n) => n.endsWith(".ts") && isFile(path.join(rulesDir, n))).sort() : [];
	// The folder must lie at <tree>/decorum/versions/<name>/ beside decorum/kernel/ (rule files import
	// ../../../kernel/src/api.ts). Elsewhere, a copy of its rules/ is checked beside a read-only link to the kernel.
	let cwd = VERSION_DIR;
	let mapBack = (abs) => recordPath(abs);
	if (path.dirname(VERSION_DIR) !== path.join(ROOT, "decorum/versions")) {
		const x = fs.mkdtempSync(path.join(SCRATCH, "tsc-"));
		const copy = path.join(x, "decorum/versions", NAME);
		fs.mkdirSync(path.join(copy, "rules"), { recursive: true });
		for (const n of ruleFiles) fs.copyFileSync(path.join(rulesDir, n), path.join(copy, "rules", n));
		fs.symlinkSync(path.join(ROOT, "decorum/kernel"), path.join(x, "decorum/kernel"));
		cwd = copy;
		const kernelLink = path.join(x, "decorum/kernel");
		mapBack = (abs) => (within(abs, copy) ? posix(path.relative(copy, abs)) : within(abs, kernelLink) ? posix(path.join("decorum/kernel", path.relative(kernelLink, abs))) : recordPath(abs));
	}
	const tsc = path.join(NODE_MODULES, "typescript", "bin", "tsc");
	if (!fs.existsSync(tsc)) return [{ code: "type_error", message: `no TypeScript compiler at ${tsc}` }];
	const args = [tsc, ...TSC_OPTIONS, "--typeRoots", path.join(NODE_MODULES, "@types"), "../../kernel/src/api.ts", "../../kernel/src/testing.ts", ...ruleFiles.map((n) => `rules/${n}`)];
	const r = run(process.execPath, args, { deadline, cwd });
	if (r.status === 0) return [];
	const findings = [];
	for (const line of (r.stdout + r.stderr).split("\n")) {
		const m = line.match(/^(.+?)\((\d+),(\d+)\): error (TS\d+): (.*)$/);
		if (!m) continue;
		const file = mapBack(path.resolve(cwd, m[1]));
		findings.push({ code: "type_error", message: `${file}:${m[2]}: ${m[4]} ${m[5]}`, file, line: Number(m[2]) });
	}
	if (findings.length === 0) findings.push({ code: "type_error", message: `tsc failed (exit ${r.status}): ${(r.stdout + r.stderr).trim().slice(0, 2000)}` });
	return findings;
}

// ------------------------------------------------------------------------------------------------------------------
// The kernel's half of the gate: `main.ts gate ...` (kernel/src/gate.ts) and `main.ts rulebook check`
// ------------------------------------------------------------------------------------------------------------------

/**
 * A copy of the tree's kernel at <dest>/decorum/: kernel/ (without node_modules) and prompts/, with
 * kernel/node_modules a link to the gate's node_modules (the tree's own, or DECORUM_NODE_MODULES). Packages then
 * resolve from the copy whatever the tree holds, and `hash kernel` of the copy equals the tree's (node_modules is not
 * hashed). Returns <dest>/decorum.
 */
function kernelCopy(dest) {
	const decorum = path.join(dest, "decorum");
	fs.mkdirSync(decorum, { recursive: true });
	fs.cpSync(path.join(ROOT, "decorum/kernel"), path.join(decorum, "kernel"), { recursive: true, filter: (src) => path.basename(src) !== "node_modules" });
	if (isDir(path.join(ROOT, "decorum/prompts"))) fs.cpSync(path.join(ROOT, "decorum/prompts"), path.join(decorum, "prompts"), { recursive: true });
	makeWritable(decorum);
	fs.symlinkSync(NODE_MODULES, path.join(decorum, "kernel", "node_modules"));
	return decorum;
}

/**
 * How the gate runs the kernel CLI for the commands that need npm packages (gate, rulebook check, run): the tree's own
 * decorum/kernel/src/main.ts when the tree has decorum/kernel/node_modules; otherwise (an exported copy, a test tree)
 * the same files copied into the scratch folder (kernelCopy). `hash` needs no package and always runs from the tree
 * (kernelHash).
 */
let kernelMain = null;
function kernelNode() {
	if (kernelMain === null)
		kernelMain = isDir(path.join(ROOT, "decorum/kernel/node_modules"))
			? path.join(ROOT, "decorum/kernel/src/main.ts")
			: path.join(kernelCopy(path.join(SCRATCH, "kernel")), "kernel/src/main.ts");
	return [kernelMain];
}
/** The node arguments of `main.ts <args>`. */
const mainArgs = (...args) => [...kernelNode(), ...args];
/** Absolute paths inside the version folder (or the tree) made relative, for messages. */
const relativeText = (text) => text.split(VERSION_DIR + path.sep).join("").split(VERSION_DIR).join(".").split(ROOT + path.sep).join("");

/**
 * Runs a command in its own process group and kills the whole group (SIGKILL) when it exits or at the step's deadline,
 * so nothing it started outlives it (node --test runs each file in a child; a trial runs git and bash). At the
 * deadline the step fails with step_timeout. Output is captured as UTF-8 (each stream capped at 64 MiB).
 */
function runGroup(cmd, args, { deadline, cwd = ROOT, env = childEnv() } = {}) {
	return new Promise((resolve, reject) => {
		let child;
		try {
			child = spawn(cmd, args, { cwd, env, detached: true, stdio: ["ignore", "pipe", "pipe"] });
		} catch (e) {
			resolve({ status: -1, stdout: "", stderr: String(e.message) });
			return;
		}
		const cap = 64 * 1024 * 1024;
		let stdout = "";
		let stderr = "";
		let timedOut = false;
		child.stdout.setEncoding("utf8").on("data", (d) => (stdout.length < cap ? (stdout += d) : null));
		child.stderr.setEncoding("utf8").on("data", (d) => (stderr.length < cap ? (stderr += d) : null));
		const killGroup = () => {
			try {
				process.kill(-child.pid, "SIGKILL");
			} catch {}
		};
		const timer = setTimeout(() => {
			timedOut = true;
			killGroup();
		}, Math.max(1, deadline - Date.now()));
		child.on("error", (e) => {
			clearTimeout(timer);
			resolve({ status: -1, stdout, stderr: stderr + String(e.message) });
		});
		child.on("exit", killGroup);
		child.on("close", (code) => {
			clearTimeout(timer);
			if (timedOut) reject(new StepTimeout(`${path.basename(cmd)} ${args.find((a) => !a.startsWith("-")) ?? ""}`.trim()));
			else resolve({ status: code ?? -1, stdout, stderr });
		});
	});
}

/** `main.ts gate <args>` (kernel/src/gate.ts): its one JSON object, or a StepFailure with `code` naming the step's problem. */
async function kernelGate(args, deadline, code) {
	const r = await runGroup(process.execPath, mainArgs("gate", ...args), { deadline });
	if (r.status === 0) {
		try {
			return JSON.parse(r.stdout.trim().split("\n").at(-1));
		} catch {}
	}
	throw new StepFailure({ code, message: `main.ts gate ${args[0]} failed (exit ${r.status}): ${relativeText((r.stderr || r.stdout).trim()).slice(0, 2000)}` });
}

/** Kernel findings as records: `file` already relative to the version folder; messages made relative. */
const asFindings = (list) => list.map((f) => ({ code: f.code, message: relativeText(f.message), file: f.file ?? null, line: f.line ?? null, key: f.key ?? null }));

// ------------------------------------------------------------------------------------------------------------------
// Step 4, rest: the rule source checks
// ------------------------------------------------------------------------------------------------------------------

/**
 * Each rule file loaded through the kernel's rule sandbox loader, as a trial loads it (`main.ts gate rules`): declared
 * key = file name (file_name), type-only imports (import), default export last (export), forbidden identifiers R-10
 * (forbidden_identifier, naming it), strippable syntax R-11 (syntax). Synchronous: step 4 runs no rule code but the
 * rule's own factory and describe, inside the sandbox.
 */
function ruleSourceChecks(deadline) {
	const r = run(process.execPath, mainArgs("gate", "rules", "--version-dir", VERSION_DIR), { deadline });
	try {
		if (r.status === 0) return asFindings(JSON.parse(r.stdout.trim().split("\n").at(-1)).findings);
	} catch {}
	return [{ code: "rule_source", message: `the rule source checks could not run (main.ts gate rules, exit ${r.status}): ${relativeText(r.stderr.trim()).slice(0, 2000)}` }];
}

// ------------------------------------------------------------------------------------------------------------------
// Step 6: rulebook check
// ------------------------------------------------------------------------------------------------------------------

/** The code of a `rulebook check` refusal (P1 06 section 7: missing_key, bad_value, text_cap). */
function rulebookCode(message) {
	if (/more than \d+|characters, more than/.test(message) && /\(R-13\)|\(R-20\)/.test(message)) return "text_cap";
	if (/: missing \(|missing \(R-18|`default` is missing/.test(message)) return "missing_key";
	if (/\/rules\/[^/]+\.ts: /.test(message) && !/rulebook\.yaml/.test(message)) return "rule_invalid";
	if (/\(R-1[279]\)|\(R-2[0-2]\)|unknown key|unknown limit|unknown top-level|not a valid/.test(message)) return "bad_value";
	return "rulebook_invalid";
}

async function stepRulebookCheck(deadline) {
	const r = run(process.execPath, mainArgs("rulebook", "check", "--version-dir", VERSION_DIR), { deadline });
	if (r.status === 0) return [];
	const raw = (r.stderr.trim() || r.stdout.trim()).replace(/^decorum-forum: /, "");
	const message = relativeText(raw).slice(0, 2000);
	if (r.status !== 2) return [{ code: "rulebook_invalid", message: `main.ts rulebook check crashed (exit ${r.status}): ${message}` }];
	const code = rulebookCode(raw);
	const fileMatch = /(?:^|\s)(rules\/[^\s:]+\.ts|rulebook\.yaml|team\/[^\s:]+)/.exec(message);
	const key =
		/(?:^|[\s:])(?:forum|thread_types\.[a-z0-9_-]+)\.([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*):/.exec(message)?.[1] ??
		/rules\/([^/\s:]+)\.ts:/.exec(message)?.[1] ??
		/key "([^"]+)"/.exec(message)?.[1] ??
		null;
	return [{ code, message: `rulebook check: ${message}`, file: fileMatch?.[1] ?? null, key }];
}

// ------------------------------------------------------------------------------------------------------------------
// Step 7: rule tests, contained
// ------------------------------------------------------------------------------------------------------------------
//
// Rule test files import the rule natively (`node --test`), so this step runs proposer code outside the rule
// sandbox. Containment, in layers:
//   - a separate process group (`node --test`, one child per file, at most two at once), killed whole with SIGKILL at
//     the step's deadline (a hang fails with step_timeout) and as soon as it exits;
//   - a heap cap (--max-old-space-size=1024) on every node process of the run (NODE_OPTIONS of the children);
//   - a scrubbed environment: only PATH, a private HOME and TMPDIR inside the step's scratch folder, a git identity and
//     an empty git config; no other variable of the caller (no API key, no NODE_OPTIONS of the caller) reaches it;
//   - cwd is a copy of the version folder at $SCRATCH/rule-tests-*/decorum/versions/<name>/, beside copies of the
//     tree's kernel/, prompts/ and v000-base (kernelCopy; node_modules linked), so nothing the tests do reaches the tree;
//   - macOS: under /usr/bin/sandbox-exec with a profile that denies all network except Unix sockets and every file
//     write outside that scratch folder and /dev. Linux: in a new user and network namespace (`unshare -rn`, no
//     network) when the kernel allows unprivileged namespaces. Elsewhere, or when neither works, only the layers above
//     apply; the step's pass message names what was used.

/** A Seatbelt string literal. */
const sbplString = (p) => `"${p.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;

/** The OS layer of the containment: { prefix: [cmd, ...args], name }. */
function osContainment(writable) {
	if (process.platform === "darwin" && isFile("/usr/bin/sandbox-exec")) {
		const profile = [
			"(version 1)",
			"(allow default)",
			"(deny network*)",
			"(allow network* (remote unix-socket))",
			"(deny file-write*)",
			`(allow file-write* (subpath ${sbplString(writable)}) (subpath "/dev"))`,
		].join("");
		const probe = spawnSync("/usr/bin/sandbox-exec", ["-p", profile, "/usr/bin/true"], { stdio: "ignore" });
		if (probe.status === 0) return { prefix: ["/usr/bin/sandbox-exec", "-p", profile], name: "sandbox-exec (no network, writes only in its scratch folder)" };
	}
	if (process.platform === "linux") {
		const probe = spawnSync("unshare", ["-rn", "true"], { stdio: "ignore" });
		if (probe.status === 0) return { prefix: ["unshare", "-rn"], name: "unshare -rn (no network)" };
	}
	return { prefix: [], name: "no OS sandbox available" };
}

/** Failing leaf tests of node's TAP output: [{ name, file, line }]. A parent whose subtest failed is not repeated. */
function tapFailures(tap, copy) {
	const out = [];
	const childFailed = new Map();
	const lines = tap.split("\n");
	for (let i = 0; i < lines.length; i++) {
		const m = /^(\s*)(not ok|ok) \d+ - (.*?)(?:\s+#\s.*)?$/.exec(lines[i]);
		if (!m) continue;
		const depth = m[1].length;
		const parent = childFailed.get(depth) === true;
		childFailed.set(depth, false);
		if (m[2] !== "not ok") continue;
		childFailed.set(depth - 4, true);
		if (parent) continue;
		let file = null;
		let line = null;
		for (let j = i + 1; j < lines.length && j < i + 40; j++) {
			if (/^\s*(not ok|ok) \d+ - /.test(lines[j])) break;
			const loc = /location: '(.+?):(\d+):\d+'/.exec(lines[j]);
			if (loc) {
				file = loc[1];
				line = Number(loc[2]);
				break;
			}
		}
		const rel = file && within(file, copy) ? posix(path.relative(copy, file)) : null;
		out.push({ name: m[3].replace(/\\#/g, "#"), file: rel, line: rel ? line : null });
	}
	return out;
}

async function stepRuleTests(deadline) {
	const rulesDir = path.join(VERSION_DIR, "rules");
	const tests = isDir(rulesDir) ? fs.readdirSync(rulesDir).filter((n) => n.endsWith(".test.ts")).sort() : [];
	if (tests.length === 0) return { pass: "no rule test files" };
	const x = fs.realpathSync(fs.mkdtempSync(path.join(SCRATCH, "rule-tests-")));
	const decorum = kernelCopy(x);
	const copy = path.join(decorum, "versions", NAME);
	fs.mkdirSync(path.dirname(copy), { recursive: true });
	fs.cpSync(VERSION_DIR, copy, { recursive: true });
	if (NAME !== ROOT_NAME) fs.cpSync(BASE_DIR, path.join(decorum, "versions", ROOT_NAME), { recursive: true });
	makeWritable(path.join(decorum, "versions"));
	const home = path.join(x, "home");
	const tmp = path.join(x, "tmp");
	fs.mkdirSync(home);
	fs.mkdirSync(tmp);
	fs.writeFileSync(path.join(home, ".gitconfig"), "[user]\n\tname = decorum-gate\n\temail = decorum-gate@localhost\n[init]\n\tdefaultBranch = main\n");
	const env = {
		PATH: process.env.PATH ?? "/usr/bin:/bin",
		HOME: home,
		TMPDIR: tmp,
		LANG: "C",
		GIT_CONFIG_NOSYSTEM: "1",
		GIT_CONFIG_GLOBAL: path.join(home, ".gitconfig"),
		NODE_OPTIONS: "--max-old-space-size=1024",
		PI_TELEMETRY: "0",
	};
	const os_ = osContainment(x);
	const nodeArgs = ["--max-old-space-size=1024", "--test", "--test-concurrency=2", "--test-reporter=tap", ...tests.map((t) => `rules/${t}`)];
	const [cmd, ...args] = [...os_.prefix, process.execPath, ...nodeArgs];
	const r = await runGroup(cmd, args, { deadline, cwd: copy, env });
	if (r.status === 0) return { pass: `${tests.length} test files passed; contained: process group, heap cap, scrubbed environment, scratch copy, ${os_.name}` };
	const fails = tapFailures(r.stdout, copy);
	if (fails.length === 0) return [{ code: "test_failed", message: `node --test failed (exit ${r.status}) with no failing test named: ${relativeText((r.stderr + r.stdout).trim()).slice(-2000)}` }];
	return fails.map((f) => ({
		code: "test_failed",
		message: `${f.file ?? "rules/"}${f.line ? `:${f.line}` : ""}: test failed: ${f.name}`,
		file: f.file,
		line: f.line,
		key: f.file ? path.basename(f.file).replace(/\.test\.ts$/, "") : null,
	}));
}

// ------------------------------------------------------------------------------------------------------------------
// Step 8: default check over the corpus (R-3, E-8)
// ------------------------------------------------------------------------------------------------------------------

const CORPUS = "decorum/kernel/test/golden/corpus.jsonl";

async function stepDefaultCheck(deadline) {
	const res = await kernelGate(["default-check", "--version-dir", VERSION_DIR, "--base-dir", BASE_DIR, "--corpus", path.join(ROOT, CORPUS)], deadline, "default_check");
	if (res.findings.length > 0) return asFindings(res.findings);
	const keys = Object.entries(res.checked ?? {});
	return { pass: keys.length ? keys.map(([k, n]) => `${k}: ${n} corpus entries`).join("; ") : "no rule added to v000-base: nothing to check" };
}

// ------------------------------------------------------------------------------------------------------------------
// Step 9: base equivalence (E-6a)
// ------------------------------------------------------------------------------------------------------------------

async function stepBaseEquivalence(deadline) {
	let parent;
	if (isRootVersion()) {
		// The root has no parent: run A is the copy of the root lock_kernel.sh recorded (its rules/ and rulebook).
		parent = path.join(ROOT, ROOT_FROZEN_COPY);
		if (!isDir(path.join(parent, "rules")))
			return [{ code: "frozen_copy_missing", message: `the root's copy recorded by lock_kernel.sh has no rules/ (${ROOT_FROZEN_COPY}); re-run lock_kernel.sh`, file: ROOT_FROZEN_COPY }];
	} else {
		const p = findParent(MANIFEST.parent);
		if (p.error) return [{ code: "parent", message: p.error, file: "manifest.json" }];
		parent = p.dir;
	}
	const res = await kernelGate(["equivalence", "--version-dir", VERSION_DIR, "--parent-dir", parent, "--base-dir", BASE_DIR], deadline, "not_equivalent");
	if (res.status === "skip") return { skip: { code: res.code ?? "rule_removed", message: relativeText(res.message) } };
	if (res.status === "fail") return asFindings(res.findings);
	return { pass: relativeText(res.message) };
}

// ------------------------------------------------------------------------------------------------------------------
// Step 10: the scripted smoke trial (`main.ts run --faux smoke`)
// ------------------------------------------------------------------------------------------------------------------

/** The smoke trial's wall clock: it must end well inside the step's 300 s (smoke_no_end otherwise). */
const SMOKE_WALL_CLOCK_SEC = 240;

async function stepSmoke(deadline) {
	const x = fs.mkdtempSync(path.join(SCRATCH, "smoke-"));
	const repo = path.join(x, "repo");
	const out = path.join(x, "out");
	const work = path.join(x, "work");
	fs.mkdirSync(repo);
	fs.writeFileSync(path.join(repo, "README.md"), "A scratch repository for the gate's smoke trial.\n");
	const g = (...args) => run("git", ["-C", repo, "-c", "user.name=decorum-gate", "-c", "user.email=decorum-gate@localhost", "-c", "commit.gpgsign=false", ...args], { deadline });
	for (const args of [["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "base"]]) {
		const r = g(...args);
		if (r.status !== 0) return [{ code: "smoke_setup", message: `git ${args[0]} in the smoke repository failed: ${r.stderr.trim()}` }];
	}
	const args = mainArgs("run", "--version-dir", VERSION_DIR, "--mode", "forum", "--faux", "smoke", "--instruction", "Write the smoke files.", "--repo", repo, "--out", out, "--work-dir", work, "--wall-clock-sec", String(SMOKE_WALL_CLOCK_SEC));
	const r = await runGroup(process.execPath, args, { deadline, env: childEnv({ PI_TELEMETRY: "0" }) });
	if (r.status === 2) return [{ code: "smoke_config", message: `the smoke trial refused the version (main.ts run exit 2): ${relativeText(r.stderr.trim()).slice(0, 2000)}` }];
	const res = await kernelGate(["trace", "--out", out], deadline, "smoke");
	const findings = asFindings(res.findings);
	if (r.status !== 0) findings.unshift({ code: "smoke_crash", message: `the smoke trial crashed (main.ts run exit ${r.status}): ${relativeText(r.stderr.trim()).slice(-1500)}`, file: null, line: null, key: null });
	if (findings.length > 0) return findings;
	const summary = JSON.parse(fs.readFileSync(path.join(out, "summary.json"), "utf8"));
	return { pass: `ended ${summary.end_reason}, valid, 0 rule errors, 0 notifications dropped, ${summary.duration_sec ?? "?"} s` };
}

// ------------------------------------------------------------------------------------------------------------------
// Step 11: real smoke (--real-smoke only; one real ansible-smoke task through the local launcher; costs money)
// ------------------------------------------------------------------------------------------------------------------

const REAL_SMOKE_DATASET = "base_forum/tasks/datasets/ansible-smoke.json";
const LAUNCHER = "base_forum/scripts/run_baseline.sh";

/** The version's trial wall clock (rulebook limits.wall_clock_sec) plus 10 minutes, in seconds (cli.md 3.1 step 11). */
function realSmokeLimit() {
	try {
		const wall = parseYaml(fs.readFileSync(path.join(VERSION_DIR, "rulebook.yaml"), "utf8"))?.limits?.wall_clock_sec;
		return (typeof wall === "number" && wall > 0 ? wall : 9000) + 600;
	} catch {
		return 9000 + 600;
	}
}

async function stepRealSmoke(deadline) {
	const launcher = path.join(ROOT, LAUNCHER);
	const dataset = path.join(ROOT, REAL_SMOKE_DATASET);
	if (!isFile(launcher) || !isFile(dataset)) return [{ code: "real_smoke_unavailable", message: `the tree has no ${!isFile(launcher) ? LAUNCHER : REAL_SMOKE_DATASET}` }];
	const task = JSON.parse(fs.readFileSync(dataset, "utf8")).tasks?.[0];
	if (typeof task !== "string") return [{ code: "real_smoke_unavailable", message: `${REAL_SMOKE_DATASET} lists no task` }];
	const jobsDir = path.join(OUT_DIR, "real-smoke");
	const jobName = `real-smoke-${new Date().toISOString().replace(/[-:]/g, "").replace(/\..*$/, "")}`;
	fs.mkdirSync(jobsDir, { recursive: true });
	const env = childEnv({ VERSION: VERSION_DIR, DATASET: dataset, TASK_IDS: task, MODE: "forum", CONCURRENCY: "1", JOBS_DIR: jobsDir, JOB_NAME: jobName });
	delete env.N_TASKS;
	delete env.TASKS;
	delete env.RULEBOOK;
	delete env.FAUX;
	const r = await runGroup("bash", [launcher], { deadline, env });
	const job = path.join(jobsDir, jobName);
	const trials = isDir(job) ? fs.readdirSync(job).map((n) => path.join(job, n)).filter((d) => isFile(path.join(d, "config.json"))) : [];
	if (trials.length === 0) return [{ code: "real_smoke_no_trial", message: `the launcher wrote no trial folder (exit ${r.status}): ${relativeText(r.stderr.trim()).slice(-1500)}`, file: recordPath(job) }];
	const findings = [];
	const results = [];
	for (const t of trials) {
		const summaryFile = path.join(t, "agent/decorum/summary.json");
		if (!isFile(summaryFile)) {
			findings.push({ code: "real_smoke_no_summary", message: `${recordPath(t)}: no agent/decorum/summary.json`, file: recordPath(t) });
			continue;
		}
		const s = JSON.parse(fs.readFileSync(summaryFile, "utf8"));
		if (s.valid !== true) findings.push({ code: "real_smoke_invalid", message: `${recordPath(t)}: the trial is not valid (validity ${s.validity}, infra_reason ${s.infra_reason})`, file: recordPath(summaryFile) });
		if (s.rule_errors !== 0) findings.push({ code: "rule_error", message: `${recordPath(t)}: ${s.rule_errors} rule errors`, file: recordPath(summaryFile) });
		let reward = null;
		try {
			reward = JSON.parse(fs.readFileSync(path.join(t, "result.json"), "utf8"))?.verifier_result?.rewards?.reward ?? null;
		} catch {}
		results.push(`${path.basename(t)}: reward ${reward ?? "none"}`);
	}
	return findings.length ? findings : { pass: `valid, 0 rule errors; the task's result is reported, not required: ${results.join("; ")} (job ${recordPath(job)})` };
}

// ------------------------------------------------------------------------------------------------------------------
// The gate
// ------------------------------------------------------------------------------------------------------------------

let staticFailed = false;
staticFailed = (await runStep("manifest", stepManifest)) || staticFailed;
staticFailed = (await runStep("kernel_hash", stepKernelHash)) || staticFailed;
staticFailed = (await runStep("frozen_content", stepFrozenContent)) || staticFailed;
if (opts.workspace) skip("outside_change", "workspace", "run with --workspace; the host's diff guard checks changes outside the version folder");
else staticFailed = (await runStep("outside_change", stepOutsideChange)) || staticFailed;
staticFailed = (await runStep("static_checks", stepStaticChecks)) || staticFailed;
staticFailed = (await runStep("type_check", stepTypeCheck)) || staticFailed;
staticFailed = (await runStep("rulebook_check", stepRulebookCheck)) || staticFailed;

LIMITS.real_smoke = realSmokeLimit();
let dynamicFailed = false;
const dynamic = [
	["rule_tests", stepRuleTests],
	["default_check", stepDefaultCheck],
	["base_equivalence", stepBaseEquivalence],
	["smoke", stepSmoke],
	["real_smoke", stepRealSmoke],
];
for (const [step, fn] of dynamic) {
	if (step === "real_smoke" && !opts.realSmoke) skip(step, "not_requested", "not run: --real-smoke not given");
	else if (staticFailed) skip(step, "static_failed", "not run: a static step failed");
	else if (dynamicFailed) skip(step, "earlier_failure", "not run: an earlier dynamic step failed");
	else dynamicFailed = await runStep(step, fn);
}

// The result, written once, atomically, after the last step (cli.md 3.2).
try {
	fs.mkdirSync(OUT_DIR, { recursive: true });
	const tmp = path.join(OUT_DIR, `.check-result.json.${process.pid}.tmp`);
	fs.writeFileSync(tmp, JSON.stringify(records, null, 2) + "\n");
	fs.renameSync(tmp, RESULT_FILE);
} catch (e) {
	envError(`cannot write ${RESULT_FILE}: ${e.message}`);
}
process.exit(records.some((r) => r.status === "fail") ? 1 : 0);
