// EXPERIMENT ONLY (branch experiment/adversarial-v2-lead): the lead-mode feature-off snapshot. main has no lead golden,
// so before any lead adversary code was written this recorded two faux lead trials (lead_snapshot_driver.ts: `smoke`
// and `roles`) on origin/main's kernel 575132d1 into lead-smoke.snapshot.json. test/lead-snapshot.test.ts runs the same
// trials on this branch's kernel, with the adversary flags absent, and asserts the normalised result is identical.
//
// What is kept, normalised (paths -> <root>, <version>, <node_modules>; timestamps, durations, ids and commit hashes
// dropped or replaced):
//   - summary.json, whole;
//   - every session file (sessions/<agent>/*.jsonl), line by line: entry ids canonical per file, timestamps, token
//     counts and costs dropped, tool-call ids and faux api ids replaced;
//   - per agent, each model call's system prompt sha256 and tool names (from the driver's calls.jsonl), in call order;
//   - runtime.log without timestamps, its lines sorted (parallel subagents finish in either order);
//   - the output folder's file list, forum.jsonl if any, and the repository's state (status, diff, untracked files).
//
// Record (from a checkout of the kernel to record, e.g. an extracted origin/main):
//   node test/golden/lead_snapshot.ts record <kernelDir> <versionDir> test/golden/lead-smoke.snapshot.json

import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

export const SNAPSHOT_FORMAT = "decorum-lead-snapshot/1";
export const SNAPSHOT_SCENARIOS = ["smoke", "roles"] as const;
export const SNAPSHOT_FILE = join(import.meta.dirname, "lead-smoke.snapshot.json");
const DRIVER = join(import.meta.dirname, "lead_snapshot_driver.ts");

// Times, and the faux provider's token counts and costs: those count the prompt's characters, so they move with the
// length of the temporary folder's path (test_all.sh gives each suite its own TMPDIR). Prompt identity is kept exactly
// by `calls` (each call's normalised system prompt sha256) and by the session messages themselves.
const TIME_KEYS = new Set(["timestamp", "started_at", "ended_at", "duration_sec", "usage", "tokens", "cost_usd", "costUsd"]);

type Json = null | boolean | number | string | Json[] | { [k: string]: Json };

function textNorm(root: string, versionDir: string): (s: string) => string {
	return (s) =>
		s
			.split(root)
			.join("<root>")
			.split(versionDir)
			.join("<version>")
			.replace(/\S*\/node_modules\//g, "<node_modules>/")
			.replace(/\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{3}Z_[0-9a-f-]{36}\.jsonl/g, "<session>.jsonl")
			.replace(/\btool:\d+:[a-z0-9]+\b/g, "<toolcall>")
			.replace(/\bfaux:\d+:[a-z0-9]+\b/g, "<faux-api>")
			.replace(/\b[0-9a-f]{40}\b/g, "<sha>")
			.replace(/\b[0-9a-f]{12}\b(?=;| this kernel)/g, "<kernel>");
}

function mapJson(v: Json, f: (s: string) => string, drop: ReadonlySet<string>): Json {
	if (typeof v === "string") return f(v);
	if (Array.isArray(v)) return v.map((x) => mapJson(x, f, drop));
	if (v !== null && typeof v === "object") return Object.fromEntries(Object.entries(v).filter(([k]) => !drop.has(k)).map(([k, x]) => [k, mapJson(x, f, drop)]));
	return v;
}

/** One session file: entry ids made canonical (e1, e2, ... in order of appearance), times dropped, text normalised. */
function sessionLines(file: string, f: (s: string) => string): Json[] {
	const ids = new Map<string, string>();
	const canon = (id: unknown) => {
		if (typeof id !== "string") return id as Json;
		if (!ids.has(id)) ids.set(id, `e${ids.size + 1}`);
		return ids.get(id)!;
	};
	return readFileSync(file, "utf8")
		.split("\n")
		.filter((l) => l.trim() !== "")
		.map((l) => {
			const o = JSON.parse(l) as { [k: string]: Json };
			if ("id" in o) o.id = canon(o.id);
			if ("parentId" in o) o.parentId = canon(o.parentId);
			return mapJson(o, f, TIME_KEYS);
		});
}

/** The normalised result of one scenario on the kernel at `kernelDir`. */
export function snapshotScenario(kernelDir: string, versionDir: string, scenario: string, adversary?: unknown): { [k: string]: Json } {
	const root = realpathSync(mkdtempSync(join(tmpdir(), "decorum-leadsnap-")));
	try {
		execFileSync(process.execPath, [DRIVER, kernelDir, scenario, versionDir, root, ...(adversary !== undefined ? [JSON.stringify(adversary)] : [])], {
			stdio: ["ignore", "pipe", "pipe"],
			env: { ...process.env, PI_TELEMETRY: "0" },
			timeout: 120_000,
		});
		const f = textNorm(root, realpathSync(versionDir));
		const out = join(root, "out");
		const repo = join(root, "repo");
		const listing = (dir: string, rel = ""): string[] =>
			readdirSync(join(dir, rel), { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? listing(dir, join(rel, e.name)) : [f(join(rel, e.name))])).sort();
		const sessions: { [agent: string]: Json[] } = {};
		for (const agent of readdirSync(join(out, "sessions")).sort()) {
			const files = readdirSync(join(out, "sessions", agent)).filter((x) => x.endsWith(".jsonl"));
			sessions[agent] = files.map((x) => sessionLines(join(out, "sessions", agent, x), f));
		}
		const calls: { [agent: string]: Json[] } = {};
		for (const l of readFileSync(join(root, "calls.jsonl"), "utf8").split("\n").filter((x) => x !== "")) {
			const c = JSON.parse(l) as { agent: string; system_sha256: string; tools: string[] };
			(calls[c.agent] ??= []).push({ system_sha256: c.system_sha256, tools: c.tools });
		}
		const git = (...args: string[]) => f(execFileSync("git", args, { cwd: repo, encoding: "utf8" }));
		const untracked = git("ls-files", "--others", "--exclude-standard").split("\n").filter((x) => x !== "").sort();
		const log = readFileSync(join(out, "runtime.log"), "utf8")
			.split("\n")
			.filter((l) => l !== "")
			.map((l) => f(l.replace(/^\[[^\]]*\] /, "")).replace(/cost=\$[0-9.]+/, "cost=$<n>"))
			.sort();
		const forum = join(out, "forum.jsonl");
		return {
			files: listing(out),
			summary: mapJson(JSON.parse(readFileSync(join(out, "summary.json"), "utf8")) as Json, f, TIME_KEYS),
			sessions,
			calls,
			runtime_log: log,
			forum: existsSync(forum) ? readFileSync(forum, "utf8").split("\n").filter((x) => x !== "").map((l) => mapJson(JSON.parse(l) as Json, f, new Set(["seq", "at"]))) : null,
			repo: {
				status: git("status", "--porcelain"),
				diff: git("diff", "--no-color"),
				untracked: Object.fromEntries(untracked.map((u) => [u, f(readFileSync(join(repo, u), "utf8"))])),
				commits: Number(git("rev-list", "--count", "HEAD").trim()),
			},
		};
	} finally {
		rmSync(root, { recursive: true, force: true });
	}
}

/** Every scenario's snapshot, with the format tag. */
export function leadSnapshot(kernelDir: string, versionDir: string): { [k: string]: Json } {
	return { format: SNAPSHOT_FORMAT, scenarios: Object.fromEntries(SNAPSHOT_SCENARIOS.map((s) => [s, snapshotScenario(kernelDir, versionDir, s)])) };
}

if (import.meta.main && process.argv[2] === "record") {
	const [kernelDir, versionDir, outFile] = process.argv.slice(3);
	if (!kernelDir || !versionDir || !outFile) {
		process.stderr.write("usage: lead_snapshot.ts record <kernelDir> <versionDir> <out.json>\n");
		process.exit(2);
	}
	const kernelSha = execFileSync(process.execPath, [join(resolve(kernelDir), "src", "main.ts"), "hash", "kernel"], { encoding: "utf8" }).trim();
	const snap = { ...leadSnapshot(resolve(kernelDir), resolve(versionDir)), recorded_on_kernel: kernelSha };
	writeFileSync(outFile, JSON.stringify(snap, null, 2) + "\n");
	process.stdout.write(`recorded ${outFile} on kernel ${kernelSha}\n`);
}
