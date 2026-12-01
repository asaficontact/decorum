// Content hashes (V-3): `hash tree <path>`, `hash version <dir>`, `hash kernel`.
//
// The algorithm is fixed byte for byte by decorum/evolver/contracts/layouts.md section 4, and its reference
// implementation is decorum/evolver/contracts/tests/reference_hash.py; this module MUST print exactly what the
// reference prints for the same files (test/hash.test.ts checks the vectors of layouts.md 4.6 and parity on
// generated trees). Command usage, the one-line output and the exit codes are contracts/cli.md section 4.
//
//   node src/main.ts hash kernel | version <dir> | tree <path>   (main.ts calls hashMain; `node src/hash.ts ...` works too)
//
// Reads no git and writes nothing.

import { createHash } from "node:crypto";
import { lstatSync, readdirSync, readFileSync } from "node:fs";
import type { Stats } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

/** Entries of a version folder that `hash version` hashes (layouts.md 4.1); manifest.json is not one of them. */
export const VERSION_ENTRIES = ["rulebook.yaml", "rules", "playbook", "team"] as const;
/** Entries of the decorum/ folder that `hash kernel` hashes (layouts.md 4.1); kernel/test/ is not one of them. */
export const KERNEL_ENTRIES = ["kernel/src", "kernel/package.json", "kernel/package-lock.json", "prompts"] as const;
/** A directory entry with exactly this name below the base folder is skipped without being read (layouts.md 4.2). */
const EXCLUDED_NAME = "node_modules";
/** SHA-256 of the empty stream: the hash of a folder with no files. */
export const EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

export const HASH_USAGE = "usage: node decorum/kernel/src/main.ts hash kernel | hash version <dir> | hash tree <path>";

/** A reason to exit 2 (missing path, symbolic link, non-regular file, non-UTF-8 name, NFC collision). */
export class HashError extends Error {}

/** The decorum/ folder of the tree this file lies in (decorum/kernel/src/hash.ts -> decorum/). */
export function decorumRoot(): string {
	return resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
}

const utf8 = new TextDecoder("utf-8", { fatal: true });

/** A raw file name as its NFC string; a name that is not valid UTF-8 is an error (layouts.md 4.3 point 2). */
export function nfcName(raw: Buffer, where: string): string {
	let name: string;
	try {
		name = utf8.decode(raw);
	} catch {
		throw new HashError(`file name is not valid UTF-8: ${where}`);
	}
	return name.normalize("NFC");
}

function lstat(path: string | Buffer, shown: string): Stats {
	try {
		return lstatSync(path);
	} catch (e) {
		if ((e as NodeJS.ErrnoException).code === "ENOENT" || (e as NodeJS.ErrnoException).code === "ENOTDIR")
			throw new HashError(`no such file or folder: ${shown}`);
		throw e;
	}
}

/**
 * Add every regular file at or under `path` to `out`, keyed by its relative path (POSIX, NFC). `prefix` is the
 * relative path of `path` itself ("" for the hashed folder); a single file at `path` is keyed by `prefix`. Paths are
 * handled as raw bytes so a name that is not valid UTF-8 can be detected rather than silently replaced.
 */
function collect(path: Buffer, shown: string, prefix: string, out: Map<string, Buffer>): void {
	const st = lstat(path, shown);
	if (st.isSymbolicLink()) throw new HashError(`symbolic link: ${shown}`);
	if (st.isFile()) {
		if (out.has(prefix)) throw new HashError(`two names equal after NFC normalisation: ${prefix}`);
		out.set(prefix, path);
		return;
	}
	if (!st.isDirectory()) throw new HashError(`not a regular file or folder: ${shown}`);
	for (const raw of readdirSync(path, { encoding: "buffer" })) {
		if (raw.equals(EXCLUDED_NAME_BYTES)) continue;
		const childShown = `${shown}/${raw.toString("utf8")}`;
		const name = nfcName(raw, childShown);
		collect(Buffer.concat([path, SLASH, raw]), childShown, prefix ? `${prefix}/${name}` : name, out);
	}
}
const EXCLUDED_NAME_BYTES = Buffer.from(EXCLUDED_NAME);
const SLASH = Buffer.from("/");

/** Content normalisation (layouts.md 4.4 point 1): every CR LF becomes LF; a lone CR is kept. */
export function normaliseContent(data: Buffer): Buffer {
	if (data.indexOf("\r\n") < 0) return data;
	const out = Buffer.allocUnsafe(data.length);
	let n = 0;
	for (let i = 0; i < data.length; i++) {
		if (data[i] === 0x0d && data[i + 1] === 0x0a) continue;
		out[n++] = data[i];
	}
	return out.subarray(0, n);
}

/** SHA-256 over the framed files (layouts.md 4.4), sorted by the UTF-8 bytes of their relative paths (4.3). */
export function digestFiles(files: Map<string, Buffer | string>): string {
	const entries = [...files].map(([rel, p]) => ({ rel: Buffer.from(rel, "utf8"), p }));
	entries.sort((a, b) => Buffer.compare(a.rel, b.rel));
	const h = createHash("sha256");
	for (const { rel, p } of entries) {
		const content = normaliseContent(readFileSync(p));
		h.update(rel);
		h.update(NUL);
		h.update(String(content.length), "ascii");
		h.update(NUL);
		h.update(content);
	}
	return h.digest("hex");
}
const NUL = Buffer.from([0]);

function requireDir(path: string): void {
	const st = lstat(path, path);
	if (st.isSymbolicLink()) throw new HashError(`symbolic link: ${path}`);
	if (!st.isDirectory()) throw new HashError(`not a folder: ${path}`);
}

function exists(path: string): boolean {
	try {
		lstatSync(path);
		return true;
	} catch {
		return false;
	}
}

function hashEntries(base: string, entries: readonly string[]): string {
	requireDir(base);
	const files = new Map<string, Buffer>();
	for (const entry of entries) {
		const p = join(base, entry);
		if (exists(p)) collect(Buffer.from(p), p, entry, files); // an absent entry contributes nothing
	}
	return digestFiles(files);
}

/** `hash tree <path>`: a folder hashes every file under it (paths relative to it); a file hashes itself under its base name. */
export function hashTree(path: string): string {
	const st = lstat(path, path);
	const files = new Map<string, Buffer>();
	if (st.isDirectory()) collect(Buffer.from(path), path, "", files);
	else collect(Buffer.from(path), path, nfcName(Buffer.from(basename(path)), path), files);
	return digestFiles(files);
}

/** `hash version <dir>`: rulebook.yaml, rules/, playbook/ and team/; manifest.json and any other entry are not hashed. */
export function hashVersion(dir: string): string {
	return hashEntries(dir, VERSION_ENTRIES);
}

/** `hash kernel`: kernel/src/**, kernel/package.json, kernel/package-lock.json and prompts/**, relative to decorum/. */
export function hashKernel(root: string = decorumRoot()): string {
	return hashEntries(root, KERNEL_ENTRIES);
}

export interface HashResult {
	/** 0: the hash was printed; 2: missing path or usage error (cli.md section 4). */
	exitCode: 0 | 2;
	/** Exactly one line (64 lowercase hex and a newline) on success, else "". */
	stdout: string;
	/** The reason on failure, else "". */
	stderr: string;
}

/**
 * `hash kernel | version <dir> | tree <path>`, given the arguments after `hash`. Returns what to print and the exit
 * code instead of printing, so callers (main.ts, tests) decide where the streams go. `root` is the decorum/ folder
 * used by `hash kernel` (default: the tree this file lies in).
 */
export function runHash(argv: readonly string[], root: string = decorumRoot()): HashResult {
	const fail = (reason: string): HashResult => ({ exitCode: 2, stdout: "", stderr: `hash: ${reason}\n` });
	const [cmd, ...rest] = argv;
	// cli.md 1.2: no `hash` command takes a flag, so any `--x` is an unknown flag (usage error).
	const flag = argv.find((a) => a.startsWith("--"));
	if (flag !== undefined) return fail(`unknown flag ${flag}\n${HASH_USAGE}`);
	const want = cmd === "kernel" ? 0 : cmd === "version" || cmd === "tree" ? 1 : -1;
	if (want < 0 || rest.length !== want || (want === 1 && !rest[0])) return fail(HASH_USAGE);
	try {
		const sha = cmd === "kernel" ? hashKernel(root) : cmd === "version" ? hashVersion(rest[0]) : hashTree(rest[0]);
		return { exitCode: 0, stdout: `${sha}\n`, stderr: "" };
	} catch (e) {
		return fail(e instanceof Error ? e.message : String(e));
	}
}

/** CLI entry: run `hash ...` (arguments after `hash`), write the streams, return the exit code. */
export function hashMain(argv: readonly string[]): number {
	const r = runHash(argv);
	if (r.stdout) process.stdout.write(r.stdout);
	if (r.stderr) process.stderr.write(r.stderr);
	return r.exitCode;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	process.exitCode = hashMain(process.argv.slice(2));
}
