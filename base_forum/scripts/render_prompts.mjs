#!/usr/bin/env node
// render_prompts: save each agent's exact system prompt into a forum trial's folder, verified against the hash the
// kernel recorded (summary.json `system_prompt_sha256`, trace.ts promptSha256 of pi's `session.systemPrompt`).
//
//   node base_forum/scripts/render_prompts.mjs <job-or-trial>... [--version-dir DIR] [--kernel-dir DIR] [--pi-package-dir DIR]... [--force] [--quiet] [--timeout-sec N] [--debug-dir DIR]
//
// A folder with agent/decorum/summary.json, or with result.json and no `*__*` subfolders, is a trial; any other
// folder is a job, whose `*__*` subfolders are its trials (`--jobs` is accepted and ignored: jobs and trials are told apart by their contents).
//
// How: the kernel's own modules are imported read-only and each agent's pi session is built the way agents.ts
// createAgent builds it (DefaultResourceLoader with the rendered forum prompt appended, the same built-in and forum
// tool names, the agent's cwd), with a faux model and no model call; `session.systemPrompt` is then hashed. The
// forum prompt comes from prompts.ts (renderManager / renderMember over managerPromptContext / memberPromptContext and
// the reference guide of tools/guide.ts), with the trial's version folder (matched by `version_sha256`), its `--set`
// overrides (`rulebook_overrides`), the limits the guide states (guideCandidates), repo, commit policy and member model (summary.json), and
// each member's role card, persona, cwd and branch (forum.jsonl plan_submitted / member_spawned; an add_member
// persona from the manager's amend_plan call in its session file). The sandbox's paths that reach pi's prompt are
// the adapter's: pi's package dir /opt/decorum/deps/node_modules/@earendil-works/pi-coding-agent (its docs paths).
// The sandbox is assumed to hold no pi context files (AGENTS.md / CLAUDE.md in the agent dir or the cwd's
// ancestors) and no SYSTEM.md; nothing from the host's filesystem can enter the reconstruction.
//
// Output, per trial: agent/decorum/prompts/<agent>.md (manager.md, m1.md, ... as in sessions/; <name>-<n>.md for a
// respawn whose prompt differs) only when the reconstruction's sha256 equals the recorded one, and always
// agent/decorum/prompts/index.json, {agent: {sha256, verified, reason?}} with the recorded sha256. A trial whose
// index.json already marks every agent verified (with the hashes summary.json records) is skipped (--force renders it again). Never fails on one trial:
// errors become `verified: false` with a reason. Exit 0 unless the arguments are wrong. Every scratch folder it makes
// (render-prompts-* under the temp dir) is removed at the end, on SIGTERM/SIGINT and at --timeout-sec.

import { createHash } from "node:crypto";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = resolve(process.env.DECORUM_ROOT ?? join(HERE, "..", ".."));
/** pi's package folder inside the sandbox (decorum_pier/agent.py: OPT/deps/node_modules, realpath of kernel/node_modules). */
export const SANDBOX_PI_PACKAGE_DIRS = ["/opt/decorum/deps/node_modules/@earendil-works/pi-coding-agent"];
export const PROMPTS_SUBDIR = "prompts";
export const INDEX_FILE = "index.json";

const USAGE = "usage: node render_prompts.mjs <job-or-trial>... [--version-dir DIR] [--kernel-dir DIR] [--pi-package-dir DIR]... [--force] [--quiet] [--timeout-sec N] [--debug-dir DIR]";

export function sha256(text) {
	return typeof text === "string" && text.length > 0 ? createHash("sha256").update(text).digest("hex") : null;
}

function readJson(path) {
	return JSON.parse(readFileSync(path, "utf8"));
}

function isDir(p) {
	try {
		return statSync(p).isDirectory();
	} catch {
		return false;
	}
}

/**
 * A trial folder: it has agent/decorum/summary.json, or result.json and no `*__*` trial subfolders (a Pier or Prime
 * job folder has a result.json of its own next to its trials).
 */
export function isTrial(dir) {
	if (existsSync(join(dir, "agent", "decorum", "summary.json"))) return true;
	if (!existsSync(join(dir, "result.json"))) return false;
	return !readdirSync(dir).some((name) => name.includes("__") && isDir(join(dir, name)));
}

/** The trial folders named by the arguments: trials as given, jobs expanded to their `*__*` subfolders. */
export function trialDirs(paths) {
	const out = [];
	for (const p of paths) {
		const dir = resolve(p);
		if (!isDir(dir)) continue;
		if (isTrial(dir)) out.push(dir);
		else for (const name of readdirSync(dir).sort()) if (name.includes("__") && isDir(join(dir, name))) out.push(join(dir, name));
	}
	return out;
}

// ---------------------------------------------------------------------------------------------------------
// The kernel, imported read-only (one module set per kernel folder)

const kernels = new Map();
/** Every scratch folder this process made (kernel work folders, staged kernel copies): removed by cleanup(). */
const tempDirs = new Set();

function scratchDir(prefix) {
	const d = mkdtempSync(join(tmpdir(), prefix));
	tempDirs.add(d);
	return d;
}

/** Removes every scratch folder and forgets the kernels whose work folders they were. Also runs at process exit. */
export function cleanup() {
	for (const d of tempDirs) rmSync(d, { recursive: true, force: true });
	tempDirs.clear();
	kernels.clear();
}
process.on("exit", cleanup);
for (const [sig, code] of [["SIGTERM", 143], ["SIGINT", 130]])
	process.on(sig, () => {
		cleanup();
		process.exit(code);
	});

async function importKernel(kernelDir) {
	let k = kernels.get(kernelDir);
	if (k) return k;
	const mod = (rel) => import(pathToFileURL(join(kernelDir, "src", rel)).href);
	const piDir = join(kernelDir, "node_modules", "@earendil-works", "pi-coding-agent");
	const piPkg = readJson(join(piDir, "package.json"));
	const piEntry = piPkg.exports?.["."]?.import ?? piPkg.main;
	const [prompts, trial, guide, manager, member, constants, hash, faux, models, pi] = await Promise.all([
		mod("prompts.ts"),
		mod("trial.ts"),
		mod("tools/guide.ts"),
		mod("tools/manager.ts"),
		mod("tools/member.ts"),
		mod("constants.ts"),
		mod("hash.ts"),
		mod("faux.ts"),
		mod("models.ts"),
		import(pathToFileURL(join(piDir, piEntry)).href),
	]);
	const work = scratchDir("render-prompts-");
	const modelRuntime = await pi.ModelRuntime.create({ authPath: join(work, "pi-auth.json"), modelsPath: join(work, "pi-models.json") });
	faux.registerFaux(modelRuntime, "smoke");
	const fauxModels = { manager: await models.resolveModel(modelRuntime, "faux/manager"), member: await models.resolveModel(modelRuntime, "faux/member") };
	k = { dir: kernelDir, prompts, trial, guide, manager, member, constants, hash, pi, modelRuntime, fauxModels, work, sha256: hash.hashKernel(resolve(kernelDir, "..")) };
	kernels.set(kernelDir, k);
	return k;
}

/** A kernel snapshot without node_modules (a Prime job's .runtime), copied to a scratch folder that links the host's. */
function stagedKernel(runtimeDir, hostKernelDir) {
	const root = scratchDir("render-prompts-kernel-");
	cpSync(join(runtimeDir, "kernel"), join(root, "kernel"), { recursive: true });
	cpSync(join(runtimeDir, "prompts"), join(root, "prompts"), { recursive: true });
	symlinkSync(join(hostKernelDir, "node_modules"), join(root, "kernel", "node_modules"));
	return join(root, "kernel");
}

/** The kernel folder whose hash is the recorded one: --kernel-dir, the host's, or the job's .runtime snapshot. */
async function kernelFor(recorded, trialDir, opts) {
	const host = resolve(opts.kernelDir ?? join(REPO_ROOT, "decorum", "kernel"));
	const k = await importKernel(host);
	if (!recorded || k.sha256 === recorded) return { k, note: null };
	const runtime = join(dirname(trialDir), ".runtime");
	if (existsSync(join(runtime, "kernel", "src")) && existsSync(join(runtime, "prompts"))) {
		try {
			const staged = opts.stagedKernels.get(runtime) ?? stagedKernel(runtime, host);
			opts.stagedKernels.set(runtime, staged);
			const s = await importKernel(staged);
			if (s.sha256 === recorded) return { k: s, note: null };
		} catch {
			/* fall back to the host kernel */
		}
	}
	return { k, note: `kernel sha256 ${recorded} differs from the kernel used (${k.sha256})` };
}

// ---------------------------------------------------------------------------------------------------------
// The trial's inputs

/** The version folder whose hash is the recorded `version_sha256`: --version-dir, the trial's or job's copy, the repo's. */
export function versionCandidates(trialDir, summary, opts) {
	const name = summary.version?.name;
	const job = dirname(trialDir);
	const c = [];
	if (opts.versionDir) c.push(resolve(opts.versionDir));
	c.push(join(trialDir, "agent", "decorum", "version"), join(trialDir, "version"), join(job, ".runtime", "version"));
	for (const cfg of [join(trialDir, "config.json"), join(job, "config.json")]) {
		try {
			const d = readJson(cfg).decorum?.version_dir;
			if (typeof d === "string") c.push(d);
		} catch {
			/* no config */
		}
	}
	if (name) c.push(join(REPO_ROOT, "decorum", "versions", name));
	return [...new Set(c)].filter((d) => existsSync(join(d, "rulebook.yaml")));
}

function findVersion(k, trialDir, summary, opts) {
	const want = summary.version?.sha256;
	const cands = versionCandidates(trialDir, summary, opts);
	for (const d of cands) {
		try {
			if (k.hash.hashVersion(d) === want) return { dir: d };
		} catch {
			/* not hashable */
		}
	}
	return { dir: null, reason: `no version folder matches version_sha256 ${want} (tried ${cands.length ? cands.join(", ") : "none"})` };
}

/** `--set` entries that reproduce summary.json `rulebook_overrides` (registry.ts parseSetEntry reads YAML values). */
export function setEntries(overrides) {
	return Object.entries(overrides ?? {}).map(([path, v]) => `${path}=${JSON.stringify(v)}`);
}

/**
 * The limits the reference guide may state, most likely first. The guide reads `rt.rulebookView.limits`, which the
 * ForumRuntime constructor computes from the version loaded *without* the `--set` entries (main.ts passes them only
 * to its own loadForumVersion, which then replaces `rt.registry`), with the wall clock the tighter of that and
 * `--wall-clock-sec`. So a `--set limits.usd_per_trial=3` trial enforces $3 (summary.json `rulebook.limits`) while
 * its agents are told the version's own figure. The launcher's wall clock is not recorded: summary.json's effective
 * one stands for it, and the version's own wall clock is the fallback when `--set` changed the wall clock.
 */
export function guideCandidates(summary, v, base) {
	const eff = summary.rulebook?.limits ?? v.rulebook.limits;
	const b = base.rulebook.limits;
	const minWall = (a, c) => (a === null ? c : c === null ? a : Math.min(a, c));
	const out = [
		{ usd_per_trial: b.usd_per_trial, wall_clock_sec: minWall(b.wall_clock_sec, eff.wall_clock_sec) },
		{ usd_per_trial: b.usd_per_trial, wall_clock_sec: b.wall_clock_sec },
		eff,
	];
	const seen = new Set();
	return out.filter((l) => {
		const key = JSON.stringify(l);
		if (seen.has(key)) return false;
		seen.add(key);
		return true;
	});
}

function readEvents(trialDir) {
	const f = join(trialDir, "agent", "decorum", "forum.jsonl");
	const out = [];
	if (!existsSync(f)) return out;
	for (const line of readFileSync(f, "utf8").split("\n")) {
		if (!line.trim()) continue;
		try {
			out.push(JSON.parse(line));
		} catch {
			/* a cut-off last line */
		}
	}
	return out;
}

/** add_members entries of the manager's amend_plan calls, in call order, from its pi session file. */
export function amendMembers(trialDir, sessionFile) {
	const out = [];
	if (!sessionFile) return out;
	const f = join(trialDir, "agent", "decorum", sessionFile);
	if (!existsSync(f)) return out;
	for (const line of readFileSync(f, "utf8").split("\n")) {
		if (!line.includes("amend_plan")) continue;
		let e;
		try {
			e = JSON.parse(line);
		} catch {
			continue;
		}
		const content = e?.message?.role === "assistant" ? e.message.content : null;
		if (!Array.isArray(content)) continue;
		for (const c of content) {
			if (c?.type !== "toolCall" || c.name !== "amend_plan") continue;
			let args = c.arguments;
			if (typeof args === "string") {
				try {
					args = JSON.parse(args);
				} catch {
					continue;
				}
			}
			for (const m of args?.add_members ?? []) out.push({ name: String(m?.name ?? "").trim() || null, persona: String(m?.persona ?? "").trim() || null });
		}
	}
	return out;
}

/** Each member's spawns (forum.jsonl member_spawned, in order) with the persona candidates to try, most likely first. */
export function memberSpawns(events, amended) {
	const team = new Map();
	for (const e of events) if (e.kind === "plan_submitted") for (const m of e.plan?.team ?? []) team.set(m.name, m);
	const spawns = new Map();
	for (const e of events) {
		if (e.kind !== "member_spawned") continue;
		const t = team.get(e.member);
		let personas;
		if (t) personas = [t.persona ?? null];
		else {
			const named = amended.filter((m) => m.name === e.member).map((m) => m.persona);
			const unnamed = amended.filter((m) => m.name === null).map((m) => m.persona);
			personas = [...new Set([...named.reverse(), ...unnamed, null])];
		}
		const list = spawns.get(e.member) ?? [];
		list.push({ role_card: e.role_card ?? null, cwd: e.cwd, branch: e.branch ?? null, personas });
		spawns.set(e.member, list);
	}
	return spawns;
}

// ---------------------------------------------------------------------------------------------------------
// pi's system prompt, as createAgent (agents.ts) builds the session

async function piSystemPrompt(k, { cwd, appendPrompt, customTools, model, thinking, piPackageDir }) {
	const pi = k.pi;
	const prev = process.env.PI_PACKAGE_DIR;
	process.env.PI_PACKAGE_DIR = piPackageDir;
	const agentDir = mkdtempSync(join(k.work, "pi-agent-"));
	try {
		const loader = new pi.DefaultResourceLoader({
			cwd,
			agentDir,
			noSkills: true,
			noPromptTemplates: true,
			noThemes: true,
			appendSystemPrompt: appendPrompt ? [appendPrompt] : [],
			// the kernel's extension only listens to tool_call; it adds nothing to the prompt
			extensionFactories: [{ name: "decorum-rulebook", factory: (api) => api.on("tool_call", async () => undefined) }],
			// the sandbox's context files and SYSTEM.md are not on this host; none is assumed (see the header)
			agentsFilesOverride: () => ({ agentsFiles: [] }),
			systemPromptOverride: () => undefined,
		});
		await loader.reload();
		const { session } = await pi.createAgentSession({
			cwd,
			agentDir,
			model,
			thinkingLevel: thinking,
			modelRuntime: k.modelRuntime,
			resourceLoader: loader,
			tools: [...k.constants.AGENT_TOOLS_DEFAULT, ...customTools.map((t) => t.name)],
			customTools,
			sessionManager: pi.SessionManager.inMemory(cwd),
			settingsManager: pi.SettingsManager.inMemory({ compaction: { enabled: true }, retry: { enabled: true, maxRetries: k.constants.MODEL_RETRIES_MAX } }),
		});
		const text = session.systemPrompt;
		try {
			session.dispose?.();
		} catch {
			/* nothing to release */
		}
		return text;
	} finally {
		if (prev === undefined) delete process.env.PI_PACKAGE_DIR;
		else process.env.PI_PACKAGE_DIR = prev;
		rmSync(agentDir, { recursive: true, force: true });
	}
}

/** The first candidate whose pi system prompt hashes to `want` (else the first candidate's text, unverified). */
async function firstMatch(k, want, candidates, piDirs = SANDBOX_PI_PACKAGE_DIRS) {
	let first = null;
	for (const c of candidates) {
		for (const piPackageDir of piDirs) {
			const text = await piSystemPrompt(k, { ...c, piPackageDir });
			const h = sha256(text);
			if (first === null) first = { text, sha256: h };
			if (want && h === want) return { text, sha256: h, verified: true };
		}
	}
	return { ...(first ?? { text: null, sha256: null }), verified: false };
}

// ---------------------------------------------------------------------------------------------------------
// One trial

/**
 * Reconstructs every agent's prompt in one trial. Returns {status: "rendered"|"skipped"|"not_forum"|"no_summary",
 * index, files} and writes the prompts folder unless `dryRun`.
 */
export async function renderTrial(trialDir, opts = {}) {
	opts.stagedKernels ??= new Map();
	const out = join(trialDir, "agent", "decorum");
	const summaryPath = join(out, "summary.json");
	if (!existsSync(summaryPath)) return { status: "no_summary", index: null };
	const promptsDir = join(out, PROMPTS_SUBDIR);
	const indexPath = join(promptsDir, INDEX_FILE);
	const summary = readJson(summaryPath);
	if (!opts.force && existsSync(indexPath)) {
		try {
			const idx = readJson(indexPath);
			const vals = Object.values(idx);
			// skipped only while it still describes this summary: every agent verified, against the recorded hashes
			const recorded = recordedHashes(summary);
			const current = Object.entries(recorded).every(([name, h]) => idx[name]?.sha256 === h);
			if (vals.length > 0 && current && vals.every((v) => v && v.verified === true)) return { status: "skipped", index: idx };
		} catch {
			/* render again */
		}
	}
	if (summary.mode !== "forum" || summary.schema_version !== 2) return { status: "not_forum", index: null };

	// the agents with a recorded hash, in sessions/ naming
	const agents = [];
	if (summary.manager?.system_prompt_sha256) agents.push({ name: summary.manager.name ?? "manager", role: "manager", want: summary.manager.system_prompt_sha256 });
	for (const m of summary.members ?? []) if (m.system_prompt_sha256) agents.push({ name: m.name, role: "member", want: m.system_prompt_sha256 });

	const index = {};
	const files = {};
	const fail = (reason) => {
		for (const a of agents) index[a.name] = { sha256: a.want, verified: false, reason };
	};
	try {
		const { k, note } = await kernelFor(summary.kernel?.sha256, trialDir, opts);
		const ver = findVersion(k, trialDir, summary, opts);
		if (!ver.dir) fail(ver.reason);
		else {
			const v = k.trial.DEFAULT_PORTS.loadVersion(ver.dir, { set: setEntries(summary.rulebook_overrides), ruleModes: [] });
			if (summary.rulebook?.description !== undefined && summary.rulebook.description !== v.rulebook.description)
				throw new Error(`the rulebook loaded with the overrides differs from the trial's (description ${JSON.stringify(v.rulebook.description)})`);
			const base = Object.keys(summary.rulebook_overrides ?? {}).length ? k.trial.DEFAULT_PORTS.loadVersion(ver.dir, { set: [], ruleModes: [] }) : v;
			const rtStub = { registry: v, rulebookView: v.rulebook, forumOption: (key) => v.rulebook.forum[key] };
			const guides = guideCandidates(summary, v, base).map((limits) => k.guide.buildReferenceGuide({ ...rtStub, rulebookView: { ...v.rulebook, limits } }));
			const commitPolicy = summary.commit_policy;
			const thinking = summary.models ?? {};
			const piDirs = [...new Set([...(opts.piPackageDirs ?? []), ...SANDBOX_PI_PACKAGE_DIRS])];
			const why = (extra) => [extra, note].filter(Boolean).join("; ");
			for (const a of agents) {
				try {
					if (a.role === "manager") {
						const cands = guides.map((guide) => ({
							cwd: summary.repo,
							appendPrompt: k.prompts.renderManager(
								k.prompts.managerPromptContext(v, { repo: summary.repo, memberModel: summary.models.member, commitPolicy, referenceGuide: guide }),
							),
							customTools: k.manager.managerTools(rtStub, a.name),
							model: k.fauxModels.manager,
							thinking: thinking.manager_thinking ?? "off",
						}));
						const r = await firstMatch(k, a.want, cands, piDirs);
						index[a.name] = r.verified ? { sha256: a.want, verified: true } : { sha256: a.want, verified: false, reason: why(`reconstruction hashes to ${r.sha256}`) };
						if (r.verified) files[`${a.name}.md`] = r.text;
						else debugDump(opts, trialDir, a.name, r.text);
						continue;
					}
					const spawns = memberSpawnsCache(opts, trialDir, summary).get(a.name);
					if (!spawns?.length) {
						index[a.name] = { sha256: a.want, verified: false, reason: "no member_spawned event in forum.jsonl" };
						continue;
					}
					// one rendering per spawn; the recorded hash is the last spawn's (createAgent overwrites it)
					const texts = [];
					for (let i = 0; i < spawns.length; i++) {
						const s = spawns[i];
						const last = i === spawns.length - 1;
						const cands = guides.flatMap((guide) =>
							s.personas.map((persona) => ({
								cwd: s.cwd,
								appendPrompt: k.prompts.renderMember(
									k.prompts.memberPromptContext(v, { name: a.name, persona, roleCard: s.role_card, cwd: s.cwd, branch: s.branch, commitPolicy, referenceGuide: guide }),
								),
								customTools: k.member.memberTools(rtStub, a.name),
								model: k.fauxModels.member,
								thinking: thinking.member_thinking ?? "off",
							})),
						);
						const r = await firstMatch(k, last ? a.want : null, last ? cands : cands.slice(0, 1), piDirs);
						texts.push({ ...r, last });
					}
					const lastR = texts[texts.length - 1];
					const groups = [];
					for (const t of texts) {
						const g = groups.find((x) => x.sha256 === t.sha256);
						if (g) g.verified ||= t.verified;
						else groups.push({ sha256: t.sha256, text: t.text, verified: t.verified });
					}
					groups.forEach((g, i) => {
						const key = i === 0 ? a.name : `${a.name}-${i + 1}`;
						if (g.verified) {
							index[key] = { sha256: a.want, verified: true };
							files[`${key}.md`] = g.text;
						} else if (g.sha256 === lastR.sha256) {
							debugDump(opts, trialDir, key, g.text);
							index[key] = { sha256: a.want, verified: false, reason: why(`reconstruction hashes to ${g.sha256}`) };
						} else {
							index[key] = { sha256: null, verified: false, reason: "an earlier spawn whose prompt differs from the last one; only the last spawn's hash is recorded" };
						}
					});
				} catch (e) {
					index[a.name] = { sha256: a.want, verified: false, reason: `error: ${e?.message ?? e}` };
				}
			}
		}
	} catch (e) {
		fail(`error: ${e?.message ?? e}`);
	}
	if (!opts.dryRun) writePrompts(promptsDir, index, files);
	return { status: "rendered", index, files };
}

/** --debug-dir: an unverified reconstruction is written there (never into the trial), to diff against. */
function debugDump(opts, trialDir, key, text) {
	if (!opts.debugDir || typeof text !== "string") return;
	mkdirSync(opts.debugDir, { recursive: true });
	writeFileSync(join(opts.debugDir, `${basename(trialDir)}.${key}.unverified.md`), text);
}

/** {agent: recorded system_prompt_sha256} of the agents that have one (summary.json manager and members[]). */
export function recordedHashes(summary) {
	const out = {};
	if (summary.manager?.system_prompt_sha256) out[summary.manager.name ?? "manager"] = summary.manager.system_prompt_sha256;
	for (const m of summary.members ?? []) if (m?.system_prompt_sha256) out[m.name] = m.system_prompt_sha256;
	return out;
}

function memberSpawnsCache(opts, trialDir, summary) {
	opts._spawns ??= new Map();
	let s = opts._spawns.get(trialDir);
	if (!s) {
		s = memberSpawns(readEvents(trialDir), amendMembers(trialDir, summary.manager?.session_file));
		opts._spawns.set(trialDir, s);
	}
	return s;
}

/** Writes the verified .md files and index.json (atomically per file); removes .md files the index no longer verifies. */
export function writePrompts(promptsDir, index, files) {
	mkdirSync(promptsDir, { recursive: true });
	for (const name of readdirSync(promptsDir)) if (name.endsWith(".md") && !Object.hasOwn(files, name)) rmSync(join(promptsDir, name), { force: true });
	const put = (name, text) => {
		const tmp = join(promptsDir, `.${name}.tmp`);
		writeFileSync(tmp, text);
		renameSync(tmp, join(promptsDir, name));
	};
	for (const [name, text] of Object.entries(files)) put(name, text);
	put(INDEX_FILE, JSON.stringify(index, null, 2) + "\n");
}

// ---------------------------------------------------------------------------------------------------------
// CLI

export function parseArgs(argv) {
	const o = { paths: [], force: false, quiet: false, versionDir: null, kernelDir: null, debugDir: null, piPackageDirs: [] };
	for (let i = 0; i < argv.length; i++) {
		const a = argv[i];
		if (a === "--force") o.force = true;
		else if (a === "--quiet") o.quiet = true;
		else if (a === "--jobs") continue;
		else if (a === "--timeout-sec") {
			const val = Number(argv[++i]);
			if (!(val > 0)) throw new Error(`${a} needs a positive number of seconds`);
			o.timeoutSec = val;
		} else if (a === "--pi-package-dir") {
			const val = argv[++i];
			if (!val) throw new Error(`${a} needs a folder`);
			o.piPackageDirs.push(val);
		}
		else if (a === "--version-dir" || a === "--kernel-dir" || a === "--debug-dir") {
			const val = argv[++i];
			if (!val) throw new Error(`${a} needs a folder`);
			o[{ "--version-dir": "versionDir", "--kernel-dir": "kernelDir", "--debug-dir": "debugDir" }[a]] = val;
		} else if (a === "-h" || a === "--help") o.help = true;
		else if (a.startsWith("--")) throw new Error(`unknown flag ${a}`);
		else o.paths.push(a);
	}
	return o;
}

export async function main(argv) {
	let o;
	try {
		o = parseArgs(argv);
	} catch (e) {
		process.stderr.write(`render_prompts: ${e.message}\n${USAGE}\n`);
		return 2;
	}
	if (o.help || o.paths.length === 0) {
		process.stderr.write(`${USAGE}\n`);
		return o.help ? 0 : 2;
	}
	if (o.timeoutSec) {
		// a deadline of its own: the launchers never wait on it longer than this (the scratch folders go too)
		setTimeout(() => {
			process.stderr.write(`render_prompts: stopped after ${o.timeoutSec} s\n`);
			cleanup();
			process.exit(0);
		}, o.timeoutSec * 1000).unref();
	}
	const trials = trialDirs(o.paths);
	const opts = { force: o.force, versionDir: o.versionDir, kernelDir: o.kernelDir, debugDir: o.debugDir, piPackageDirs: o.piPackageDirs, stagedKernels: new Map() };
	const tally = { trials: 0, skipped: 0, notForum: 0, noSummary: 0, agents: 0, verified: 0, byRole: {} };
	try {
		for (const t of trials) {
			let r;
			try {
				r = await renderTrial(t, opts);
			} catch (e) {
				process.stderr.write(`render_prompts: ${basename(t)}: ${e?.message ?? e}\n`);
				continue;
			}
			if (r.status === "skipped") tally.skipped++;
			else if (r.status === "not_forum") tally.notForum++;
			else if (r.status === "no_summary") tally.noSummary++;
			if (r.status !== "rendered") continue;
			tally.trials++;
			const entries = Object.entries(r.index);
			for (const [name, e] of entries) {
				const role = name === "manager" ? "manager" : "member";
				const b = (tally.byRole[role] ??= { verified: 0, total: 0 });
				b.total++;
				tally.agents++;
				if (e.verified) {
					b.verified++;
					tally.verified++;
				}
			}
			if (!o.quiet) {
				const ok = entries.filter(([, e]) => e.verified).length;
				const bad = entries.filter(([, e]) => !e.verified).map(([n, e]) => `${n}: ${e.reason}`);
				process.stdout.write(`${basename(t)}: ${ok}/${entries.length} verified${bad.length ? `\n  ${bad.join("\n  ")}` : ""}\n`);
			}
		}
		const roles = Object.entries(tally.byRole)
			.map(([r, b]) => `${r} ${b.verified}/${b.total}`)
			.join(", ");
		process.stdout.write(
			`render_prompts: ${tally.verified}/${tally.agents} agents verified in ${tally.trials} trials${roles ? ` (${roles})` : ""}; ` +
				`skipped ${tally.skipped} already verified; ${tally.notForum} not forum mode; ${tally.noSummary} without summary.json\n`,
		);
	} finally {
		cleanup();
	}
	return 0;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
	main(process.argv.slice(2)).then(
		(code) => process.exit(code),
		(e) => {
			process.stderr.write(`render_prompts: ${e?.stack ?? e}\n`);
			process.exit(0);
		},
	);
}
