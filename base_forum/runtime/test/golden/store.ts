// Golden files and their pins. One file per mode (GROUPS): forum.golden.json, single.golden.json, vote.golden.json,
// peer-review.golden.json, each holding the normalised goldens of that mode's scenarios. The three comparison-mode
// files are pinned by SHA-256 in PINNED (W0.6): they are never re-recorded, and golden.test.ts checks their hashes.

import { createHash } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Mode } from "../../src/runtime.ts";
import type { Golden } from "./normalise.ts";
import { GOLDEN_FORMAT } from "./normalise.ts";

export const GOLDEN_DIR = import.meta.dirname;
export const PINNED_FILE = join(GOLDEN_DIR, "PINNED");

/** The groups whose golden files are pinned: the comparison modes. */
export const PINNED_GROUPS: readonly Mode[] = ["single", "vote", "peer-review"];

export interface GoldenFile {
	format: string;
	group: Mode;
	scenarios: Record<string, Golden>;
}

export const goldenFileName = (group: Mode) => `${group}.golden.json`;

export function readGoldenFile(group: Mode): GoldenFile | null {
	const f = join(GOLDEN_DIR, goldenFileName(group));
	return existsSync(f) ? (JSON.parse(readFileSync(f, "utf8")) as GoldenFile) : null;
}

export function serialise(file: GoldenFile): string {
	return JSON.stringify(file, null, "\t") + "\n";
}

export function sha256File(path: string): string {
	return createHash("sha256").update(readFileSync(path)).digest("hex");
}

/** PINNED: one `<sha256>  <file name>` line per pinned golden file (sha256sum's format); # starts a comment. */
export function readPinned(): Map<string, string> {
	const pins = new Map<string, string>();
	if (!existsSync(PINNED_FILE)) return pins;
	for (const line of readFileSync(PINNED_FILE, "utf8").split("\n")) {
		const l = line.trim();
		if (!l || l.startsWith("#")) continue;
		const m = /^([0-9a-f]{64})\s+(\S+)$/.exec(l);
		if (!m) throw new Error(`PINNED: malformed line: ${l}`);
		pins.set(m[2]!, m[1]!);
	}
	return pins;
}

/** Throws when a group's golden file is pinned: a pinned golden is never re-recorded. */
export function assertRecordable(group: Mode): void {
	const name = goldenFileName(group);
	if (readPinned().has(name)) throw new Error(`${name} is pinned (test/golden/PINNED) and is never re-recorded.`);
}

/** Write one group's golden file; refuses a pinned one. */
export function writeGoldenFile(group: Mode, goldens: Golden[]): string {
	assertRecordable(group);
	const file: GoldenFile = { format: GOLDEN_FORMAT, group, scenarios: Object.fromEntries(goldens.map((g) => [g.scenario, g])) };
	const path = join(GOLDEN_DIR, goldenFileName(group));
	writeFileSync(path, serialise(file));
	return path;
}

/** Add a comparison-mode golden file's hash to PINNED, once. */
export function pin(group: Mode): void {
	if (!PINNED_GROUPS.includes(group)) throw new Error(`Only the comparison modes' goldens are pinned, not ${group}.`);
	const name = goldenFileName(group);
	const pins = readPinned();
	if (pins.has(name)) throw new Error(`${name} is already pinned.`);
	const head = existsSync(PINNED_FILE)
		? readFileSync(PINNED_FILE, "utf8")
		: "# SHA-256 of the comparison-mode golden files, pinned at M0 (W0.6). Never re-recorded; golden.test.ts checks each hash.\n";
	writeFileSync(PINNED_FILE, `${head}${sha256File(join(GOLDEN_DIR, name))}  ${name}\n`);
}
