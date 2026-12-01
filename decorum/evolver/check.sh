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
# STATE AT phase1/m6a-scripts (before M4). Implemented: arguments, environment checks, records and output, per-step
# time limits, step 1 manifest, step 2 kernel_hash, step 3 frozen_content and outside_change, step 4 static_checks
# (version folder entries, symbolic links, rules/ file names and sibling tests, unlisted changes), step 5 type_check.
# NOT YET IMPLEMENTED (see the PENDING section below): step 4's rule source checks, step 6 rulebook_check, steps 7 to
# 11. Each records `fail` with code `not_implemented`, so the gate cannot pass before they exist.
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
import { spawnSync } from "node:child_process";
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
/** Where lock_kernel.sh keeps the root's frozen copy (rulebook.yaml, playbook/, team/): step 3 for the root. */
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
/** Per-step time limits in seconds (cli.md 3.1). Step 11's is the trial's wall clock plus 10 minutes (set when wired). */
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
process.on("exit", () => {
	if (SCRATCH) fs.rmSync(SCRATCH, { recursive: true, force: true });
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
 * The one place the gate invokes the kernel CLI (cli.md section 4): `hash kernel | version <dir> | tree <path>`.
 * Until main.ts wires its `hash` subcommand, hash.ts is run directly; at that point the command becomes
 * [path.join(ROOT, "decorum/kernel/src/main.ts"), "hash", ...args].
 * Returns { sha } or { error }.
 */
function kernelHash(args, deadline) {
	const r = run(process.execPath, [path.join(ROOT, "decorum/kernel/src/hash.ts"), ...args], { deadline });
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
 * Run one step under its time limit. `fn(deadline)` returns a list of fail findings (empty: pass) or
 * { pass: message } for a pass that carries a message. Returns true when the step failed.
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

async function stepStaticChecks() {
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
	findings.push(...pendingRuleSourceChecks());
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
// PENDING UNTIL M4. These parts need kernel work that is not on phase1/main yet (the rule source checks, `main.ts
// rulebook check`, the corpus of E-8, the golden scenarios run against a version folder, the scripted and real trial
// with --version-dir). Each records `fail` with code `not_implemented`, so the gate can never pass before they exist.
// Replace each function body when its kernel part lands; keep the step names and codes of cli.md 3.1 and P1 06 7.
// ------------------------------------------------------------------------------------------------------------------

const pending = (what) => [{ code: "not_implemented", message: `not implemented until M4: ${what}` }];

/** Step 4, rest: declared key equals the file name (file_name), type-only imports (import), default export last
 * (export), forbidden identifiers R-10 (forbidden_identifier), strippable syntax R-11 (syntax). */
function pendingRuleSourceChecks() {
	return pending("rule source checks (declared key = file name, type-only imports, default export last, forbidden identifiers R-10, strippable syntax R-11)");
}
/** Step 6: `main.ts rulebook check --version-dir` (missing_key, bad_value, text_cap; R-13, R-17 to R-22). */
async function stepRulebookCheck() {
	return pending("rulebook check (main.ts rulebook check: schema, completeness, text caps)");
}
/** Step 7: `node --test` over rules/*.test.ts (test_failed with the test name; a hang is step_timeout). */
async function stepRuleTests() {
	return pending("rule tests (node --test over rules/*.test.ts)");
}
/** Step 8: added rules are no-ops under their default on the recorded corpus (default_not_noop, key and hook). */
async function stepDefaultCheck() {
	return pending("default check over the recorded corpus (E-8)");
}
/** Step 9 (E-6a): golden scenarios, parent vs parent's rulebook with this version's rules (not_equivalent;
 * skip rule_removed). For the root, against the goldens recorded by lock_kernel.sh. */
async function stepBaseEquivalence() {
	return pending("base equivalence (E-6a)");
}
/** Step 10: the scripted forum trial with this version's rulebook (rule_error, notifications_dropped, smoke_no_end). */
async function stepSmoke() {
	return pending("scripted smoke trial");
}
/** Step 11 (--real-smoke): one real ansible-smoke task, job folder under the result folder. */
async function stepRealSmoke() {
	return pending("real smoke (one ansible-smoke task)");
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
