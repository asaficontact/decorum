// W4.1: the contract fixture trials `trial-decisions/`, `trial-rule-error/` and `trial-failed/`
// (decorum/evolver/contracts/fixtures/) regenerated from the real kernel by scripted scenarios on `v900-fixture`.
// Not a test file: test/fixture-trials.test.ts runs the scenarios and checks the invariants; this file is also the
// regeneration command (run from decorum/kernel):
//
//   node --import ./test/isolate-git.ts test/fixture-trials.ts write [--out <fixtures folder>]
//
// which runs both scenarios, writes the three folders (default: the contract fixtures folder), updates the trial rows
// of `results-complete.json` and `results-incomplete.json` the collector derives from them (cost, duration), and
// prints every value that differs from the folders it replaced. `... fixture-trials.ts check` prints the same report
// and the invariant problems without writing anything. A change of the committed fixtures is a contract change
// (contracts/CHANGELOG.md, parallel-work-plan.md section 7).
//
// The scenarios (P1 05 W4.1): `trial-decisions/` holds the double refusal (m2 closes m1's K1: `task.close` refuses,
// `task.verify` also refuses), the deferral (m2 proposes K3 under `plan.amend: propose`; the manager approves), the
// notification (`member.idle: tell_manager` after m2's second idle turn) and the routing change (the manager's
// `@m1` post in the general thread under `thread.notify: mentions`). `trial-rule-error/` holds one rule error: m1
// closes K1 without evidence and `task.verify` throws. v900's own `task.verify.ts` cannot throw, so that trial runs
// a copy of v900-fixture whose `task.verify.ts` has one injected fault (an unguarded `event.evidence.trim()`), and
// nothing else changed. `trial-failed/` is `trial-decisions/` with reward 0; `trial-no-summary/` stays hand-made.
//
// After the run, the folders are made into fixtures. Only these are set, never anything the kernel decided:
// - identity fields to the fixture constants: `version.sha256`, `kernel.sha256`, `kernel.version` (W4.1; so the
//   fixtures never carry a real kernel hash and Q-MC-1 keeps passing), and the other values the fixture world fixes
//   and a scratch run cannot: the models and thinking levels (the trial's `config.json` names them), the repository
//   path (`/app`, as in `config.json`), and `base_sha` / `final_sha` (the fixture task repository's);
// - times: shifted by one offset so the trial starts when the replaced fixture's did (`result.json` around it);
//   session file names move with them;
// - `config.json`, `result.json`, `verifier/` and `agent/decorum/kernel_exit.json` are Pier's and the adapter's,
//   copied from the replaced folders.

import assert from "node:assert/strict";
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { hasMade, settled, undecidedRequests } from "../src/faux.ts";
import type { AgentScript, ScriptAction, ScriptedTrial, ScriptTurn } from "../src/testing.ts";
import { call, runScriptedTrial, say } from "../src/testing.ts";
import { tempDir } from "./helpers.ts";
import { eventProblems, summaryProblems } from "./trace-validate.ts";

export const CONTRACTS_DIR = join(import.meta.dirname, "..", "..", "evolver", "contracts");
export const FIXTURES_DIR = join(CONTRACTS_DIR, "fixtures");
export const V900_DIR = join(FIXTURES_DIR, "v900-fixture");
export const REGENERATED = ["trial-decisions", "trial-rule-error", "trial-failed"] as const;
type FixtureName = (typeof REGENERATED)[number];
/** Pier's and the adapter's files of a trial folder: copied from the replaced fixture, never regenerated. */
const PIER_FILES = ["config.json", "result.json", "verifier", "agent/decorum/kernel_exit.json"];
const AGENT_DIR = "agent/decorum";
const SHA_PLACEHOLDER = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";

// ---------------------------------------------------------------------------------------------------------
// The scenarios
// ---------------------------------------------------------------------------------------------------------

/** `npm test` succeeds in the scratch repository: `task.verify: test_run` accepts it as a test run. */
const REPO_FILES = {
	"README.md": "A scratch repository for the contract fixture trials.\n",
	"package.json": `${JSON.stringify({ name: "fixture-task", version: "1.0.0", private: true, scripts: { test: "node -e \"console.log('3 passing')\"" } }, null, 2)}\n`,
};
const TEST_COMMAND = "npm test";
const EVIDENCE = "[placeholder evidence: command and its output]";
/** The rulebook's wall clock, so the resolved rulebook in the trace equals v900's `rulebook.yaml`. */
const WALL_CLOCK_SEC = 9000;

const turn = (t: ScriptTurn) => t as unknown as Parameters<typeof hasMade>[0];
const briefOf = (seen: string) => /\[brief\] Task (K\d+)/.exec(seen)?.[1] ?? null;

function plan(area: "alpha" | "beta") {
	return {
		tasks: [
			{ title: `Implement the change in ${area}`, goal: "[placeholder goal of K1]", instructions: "[placeholder instructions of K1]", owner: "m1", collaborators: [], depends_on: [], files: [], labels: [] },
			{ title: "Add tests for the change", goal: "[placeholder goal of K2]", instructions: "[placeholder instructions of K2]", owner: "m2", collaborators: [], depends_on: [], files: [], labels: [] },
		],
		team: [
			{ name: "m1", role_card: "implementer" },
			{ name: "m2", role_card: "tester" },
		],
		threads: [{ type: "work", title: `${area} change`, goal: "[placeholder thread goal]", tasks: ["K1", "K2"] }],
	};
}

/** m1's change: one `write` and one `edit` of `<area>/core.py` (the summary's `edits.by_tool`), or null once made. */
function editsOf(area: "alpha" | "beta", t: ScriptTurn): ScriptAction | null {
	const file = `${area}/core.py`;
	if (!hasMade(turn(t), "write")) return call("write", { path: file, content: "def change():\n    return 1\n" });
	if (!hasMade(turn(t), "edit")) return call("edit", { path: file, edits: [{ oldText: "return 1", newText: "return 2" }] });
	return null;
}

/**
 * The manager: submits the plan, (optionally) posts `@m1` in the general thread, approves every request, waits until
 * K1 and K2 are settled, (optionally) cancels the proposed K3, closes the work thread and ends.
 */
function managerScript(area: "alpha" | "beta", o: { noteToM1: boolean; cancelK3: boolean }): AgentScript {
	return (t): ScriptAction => {
		if (!hasMade(turn(t), "submit_plan")) return call("submit_plan", plan(area));
		if (o.noteToM1 && !hasMade(turn(t), "post")) return call("post", { thread: "T1", text: "@m1 [placeholder note to m1]", kind: "note" });
		const requests = undecidedRequests(turn(t));
		if (requests.length > 0) return call("decide", { request: requests[0]!, decision: "approve", note: "[placeholder note]" });
		const waits = t.made.filter((c) => c.tool === "wait").length;
		if (!settled(t.seen, ["K1", "K2"]) && waits < 40) return t.made.at(-1)?.tool === "wait" ? call("list_tasks") : call("wait", { timeout_sec: 30 });
		if (o.cancelK3 && !hasMade(turn(t), "amend_plan")) return call("amend_plan", { cancel_tasks: [{ id: "K3", reason: "[placeholder reason]" }] });
		if (!hasMade(turn(t), "close_thread")) return call("close_thread", { thread: "T2", summary: "[placeholder closing summary]" });
		return say("Done: every task is settled.");
	};
}

/** `trial-decisions/`: the double refusal, the deferral, the notification and the routing change (see the header). */
export function runDecisionsScenario(versionDir: string = V900_DIR): Promise<ScriptedTrial> {
	// m1 waits for m2's question (after m2's refused close), answers it, runs the tests and closes K1.
	const m1: AgentScript = (t) => {
		if (briefOf(t.seen) === null) return say("I have no task yet.");
		if (!t.seen.includes("[placeholder question]")) return call("wait", { timeout_sec: 600 });
		if (!hasMade(turn(t), "post")) return call("post", { thread: "T2", text: "@m2 [placeholder answer]", kind: "answer" });
		const edits = editsOf("alpha", t);
		if (edits !== null) return edits;
		if (!hasMade(turn(t), "bash")) return call("bash", { command: TEST_COMMAND });
		if (!hasMade(turn(t), "close_task")) return call("close_task", { task: "K1", summary: "[placeholder summary]", evidence: EVIDENCE });
		return say("Done with K1.");
	};
	// m2 tries to close m1's K1 (refused twice over), asks m1, waits for the answer, ends two turns idle (the second
	// tells the manager), proposes K3 (deferred to the manager), runs the tests and closes K2.
	const m2: AgentScript = (t) => {
		if (briefOf(t.seen) === null) return say("I have no task yet.");
		if (!hasMade(turn(t), "close_task", (i) => i.task === "K1")) return call("close_task", { task: "K1", summary: "[placeholder summary]", evidence: EVIDENCE });
		if (!hasMade(turn(t), "post")) return call("post", { thread: "T2", text: "@m1 [placeholder question]", kind: "question" });
		if (!t.seen.includes("[placeholder answer]")) return call("wait", { timeout_sec: 600 });
		if (!t.seen.includes("this is idle turn 2 in a row")) return say("Still working on K2.");
		if (!hasMade(turn(t), "propose_task")) return call("propose_task", { title: "Cover the empty-input case", goal: "[placeholder goal of K3]", depends_on: [], files: [] });
		if (!hasMade(turn(t), "bash")) return call("bash", { command: TEST_COMMAND });
		if (!hasMade(turn(t), "close_task", (i) => i.task === "K2")) return call("close_task", { task: "K2", summary: "[placeholder summary]", evidence: EVIDENCE });
		return say("Done with K2.");
	};
	return runScriptedTrial({ versionDir, manager: managerScript("alpha", { noteToM1: true, cancelK3: true }), members: { m1, m2 }, repoFiles: REPO_FILES, wallClockSec: WALL_CLOCK_SEC, commitPolicy: "leave" });
}

/** The line of v900's `task.verify.ts` after which the fault is injected. */
const FAULT_ANCHOR = `if (value === "off" || event.actor.role === "manager") return allow();`;
const FAULT_LINE = "const evidence = event.evidence.trim(); // FAULT injected for the fixture trial-rule-error: evidence may be null";

/** A copy of v900-fixture whose `task.verify.ts` has one injected fault (see the header); returns its folder. */
export function faultyV900(from: string = V900_DIR): string {
	const dir = join(tempDir("decorum-v900-fault-"), "v900-fixture");
	cpSync(from, dir, { recursive: true });
	const file = join(dir, "rules", "task.verify.ts");
	const src = readFileSync(file, "utf8");
	assert.equal(src.split(FAULT_ANCHOR).length, 2, `${file}: the fault anchor must occur exactly once`);
	writeFileSync(file, src.replace(FAULT_ANCHOR, `${FAULT_ANCHOR}\n      ${FAULT_LINE}`));
	return dir;
}

/** `trial-rule-error/`: m1 closes K1 without evidence and the (faulty) `task.verify` throws; m2 closes K2 properly. */
export function runRuleErrorScenario(): Promise<ScriptedTrial> {
	const m1: AgentScript = (t) => {
		if (briefOf(t.seen) === null) return say("I have no task yet.");
		if (!hasMade(turn(t), "post")) return call("post", { thread: "T2", text: "[placeholder progress note]", kind: "note" });
		const edits = editsOf("beta", t);
		if (edits !== null) return edits;
		if (!hasMade(turn(t), "close_task")) return call("close_task", { task: "K1", summary: "[placeholder summary]" });
		return say("Done with K1.");
	};
	const m2: AgentScript = (t) => {
		if (briefOf(t.seen) === null) return say("I have no task yet.");
		if (!hasMade(turn(t), "bash")) return call("bash", { command: TEST_COMMAND });
		if (!hasMade(turn(t), "close_task")) return call("close_task", { task: "K2", summary: "[placeholder summary]", evidence: EVIDENCE });
		return say("Done with K2.");
	};
	return runScriptedTrial({ versionDir: faultyV900(), manager: managerScript("beta", { noteToM1: false, cancelK3: false }), members: { m1, m2 }, repoFiles: REPO_FILES, wallClockSec: WALL_CLOCK_SEC, commitPolicy: "leave" });
}

// ---------------------------------------------------------------------------------------------------------
// From a trial to a fixture folder
// ---------------------------------------------------------------------------------------------------------

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type Obj = { [key: string]: Json };

const readJson = (file: string): Obj => JSON.parse(readFileSync(file, "utf8")) as Obj;
const readLines = (file: string): Obj[] =>
	readFileSync(file, "utf8")
		.split("\n")
		.filter((l) => l.trim() !== "")
		.map((l) => JSON.parse(l) as Obj);
const writeJson = (file: string, x: Json) => writeFileSync(file, `${JSON.stringify(x, null, 2)}\n`);
const writeLines = (file: string, xs: Json[]) => writeFileSync(file, xs.map((x) => `${JSON.stringify(x)}\n`).join(""));

/** Every file under `dir`, relative, sorted. */
export function filesUnder(dir: string): string[] {
	const out: string[] = [];
	const walk = (d: string) => {
		for (const n of readdirSync(d).sort()) {
			const p = join(d, n);
			if (statSync(p).isDirectory()) walk(p);
			else out.push(relative(dir, p));
		}
	};
	walk(dir);
	return out.sort();
}

/** Maps every string (and object key-free value) of a JSON value. */
function mapStrings(x: Json, f: (s: string) => string): Json {
	if (typeof x === "string") return f(x);
	if (Array.isArray(x)) return x.map((v) => mapStrings(v, f));
	if (x !== null && typeof x === "object") return Object.fromEntries(Object.entries(x).map(([k, v]) => [k, mapStrings(v, f)]));
	return x;
}

const ISO_RE = /\b(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d{3})?Z/g;
const SESSION_NAME_RE = /^(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})-(\d{3})Z_(.+)$/;

function shiftIso(s: string, offsetMs: number): string {
	return s.replace(ISO_RE, (m, _base: string, ms: string | undefined) => {
		const t = new Date(Date.parse(m) + offsetMs).toISOString();
		return ms === undefined ? `${t.slice(0, 19)}Z` : t;
	});
}

function shiftSessionName(name: string, offsetMs: number): string {
	const m = SESSION_NAME_RE.exec(name);
	if (m === null) return name;
	const t = new Date(Date.parse(`${m[1]}T${m[2]}:${m[3]}:${m[4]}.${m[5]}Z`) + offsetMs).toISOString();
	return `${t.slice(0, 10)}T${t.slice(11, 13)}-${t.slice(14, 16)}-${t.slice(17, 19)}-${t.slice(20, 23)}Z_${m[6]}`;
}

/** What a fixture's agents ran on, from the fixture it replaces (`summary.json` `models`, its session files' `api`). */
interface AgentModel {
	readonly provider: string;
	readonly model: string;
	readonly thinking: string;
	readonly api: string;
}

function templateModels(template: string): { manager: AgentModel; member: AgentModel } {
	const s = readJson(join(template, AGENT_DIR, "summary.json"));
	const models = s.models as Obj;
	const apiOf = (agent: string): string => {
		const dir = join(template, AGENT_DIR, "sessions", agent);
		for (const f of readdirSync(dir))
			for (const l of readLines(join(dir, f))) {
				const msg = l.message as Obj | undefined;
				if (msg?.role === "assistant" && typeof msg.api === "string") return msg.api;
			}
		throw new Error(`${dir}: no assistant message with an api`);
	};
	const split = (id: string) => ({ provider: id.slice(0, id.indexOf("/")), model: id.slice(id.indexOf("/") + 1) });
	const member = (s.members as Obj[])[0]!.name as string;
	return {
		manager: { ...split(models.manager as string), thinking: models.manager_thinking as string, api: apiOf("manager") },
		member: { ...split(models.member as string), thinking: models.member_thinking as string, api: apiOf(member) },
	};
}

/**
 * Builds the fixture folder `dest` from a finished scripted trial and the fixture folder it replaces (`template`):
 * the trial's `summary.json`, `forum.jsonl` and `sessions/` with only the values of the header set, plus Pier's files
 * of the template.
 */
export function buildFixtureFolder(trial: ScriptedTrial, template: string, dest: string): void {
	const old = readJson(join(template, AGENT_DIR, "summary.json"));
	const oldStart = (readLines(join(template, AGENT_DIR, "forum.jsonl"))[0] as Obj).at as string;
	const models = templateModels(template);
	assert.notEqual(template, dest, "buildFixtureFolder: the template must be a separate folder");

	const summary = readJson(join(trial.outDir, "summary.json"));
	const offsetMs = Date.parse(oldStart) - Date.parse(summary.started_at as string);
	const repos = new Set([trial.repo]);
	try {
		repos.add(realpathSync(trial.repo));
	} catch {
		/* the scratch repository may be gone */
	}
	const fix = (s: string): string => {
		let out = s;
		for (const r of repos) out = out.split(r).join("/app");
		return shiftIso(out, offsetMs);
	};
	const id = (old.version as Obj).sha256 as string;
	const kernel = old.kernel as Obj;
	const identity = (o: Obj) => {
		if (o.version !== undefined) o.version = { ...(o.version as Obj), sha256: id };
		if (o.kernel !== undefined) o.kernel = { ...(o.kernel as Obj), version: kernel.version as string, sha256: kernel.sha256 as string };
	};

	// sessions: names shifted; paths, times, providers, models and thinking levels set
	const sessionNames = new Map<string, string>();
	const sessions: { rel: string; lines: Json[] }[] = [];
	const sessionsDir = join(trial.outDir, "sessions");
	for (const agent of readdirSync(sessionsDir).sort()) {
		const m = agent === "manager" ? models.manager : models.member;
		for (const name of readdirSync(join(sessionsDir, agent)).sort()) {
			const renamed = shiftSessionName(name, offsetMs);
			sessionNames.set(`sessions/${agent}/${name}`, `sessions/${agent}/${renamed}`);
			const lines = readLines(join(sessionsDir, agent, name)).map((l) => {
				const x = mapStrings(l, fix) as Obj;
				if (x.type === "model_change") Object.assign(x, { provider: m.provider, modelId: m.model });
				if (x.type === "thinking_level_change") x.thinkingLevel = m.thinking;
				const msg = x.message as Obj | undefined;
				if (msg !== undefined) {
					if (typeof msg.timestamp === "number") msg.timestamp += offsetMs;
					if (msg.role === "assistant") Object.assign(msg, { api: m.api, provider: m.provider, model: m.model });
				}
				return x;
			});
			sessions.push({ rel: `sessions/${agent}/${renamed}`, lines });
		}
	}

	// forum.jsonl: paths and times; the identity fields of trial_started
	const events = trial.events.map((e) => mapStrings(e as unknown as Json, fix) as Obj);
	identity(events[0]!);

	// summary.json
	const s = mapStrings(summary, fix) as Obj;
	identity(s);
	s.models = old.models as Json;
	const man = s.manager as Obj;
	Object.assign(man, { model: (old.manager as Obj).model, thinking: (old.manager as Obj).thinking, session_file: sessionNames.get(man.session_file as string) ?? man.session_file });
	for (const m of s.members as Obj[]) m.session_file = sessionNames.get(m.session_file as string) ?? m.session_file;
	s.base_sha = (old.base_sha as Json) ?? SHA_PLACEHOLDER;
	s.final_sha = (old.final_sha as Json) ?? SHA_PLACEHOLDER;

	// write
	rmSync(dest, { recursive: true, force: true });
	mkdirSync(join(dest, AGENT_DIR), { recursive: true });
	writeJson(join(dest, AGENT_DIR, "summary.json"), s);
	writeLines(join(dest, AGENT_DIR, "forum.jsonl"), events);
	for (const { rel, lines } of sessions) {
		mkdirSync(join(dest, AGENT_DIR, rel, ".."), { recursive: true });
		writeLines(join(dest, AGENT_DIR, rel), lines);
	}
	for (const f of PIER_FILES.filter((x) => existsSync(join(template, x)))) {
		mkdirSync(join(dest, f, ".."), { recursive: true });
		cpSync(join(template, f), join(dest, f), { recursive: true });
	}
}

/** `trial-failed/`: `trial-decisions/` (agent side) with the reward-0 Pier files of the fixture it replaces. */
export function buildFailedFolder(decisions: string, template: string, dest: string): void {
	assert.notEqual(template, dest, "buildFailedFolder: the template must be a separate folder");
	rmSync(dest, { recursive: true, force: true });
	cpSync(decisions, dest, { recursive: true });
	for (const f of PIER_FILES.filter((x) => !x.startsWith(AGENT_DIR) && existsSync(join(template, x)))) {
		rmSync(join(dest, f), { recursive: true, force: true });
		cpSync(join(template, f), join(dest, f), { recursive: true });
	}
}

/**
 * The trial rows of the results fixtures the collector derives from these folders follow them (`cost_usd`,
 * `duration_sec`, and the `summary.cost_usd` total). The files are edited in place, value by value, so nothing else
 * of their text changes.
 */
export function updateResultsFixtures(fixtures: string): void {
	for (const name of ["results-complete.json", "results-incomplete.json"]) {
		const file = join(fixtures, name);
		if (!existsSync(file)) continue;
		let text = readFileSync(file, "utf8");
		const r = JSON.parse(text) as Obj;
		const setAfter = (from: number, key: string, value: number): number => {
			const re = new RegExp(`"${key}": [^,\\n]+`, "g");
			re.lastIndex = from;
			const m = re.exec(text);
			if (m === null) throw new Error(`${file}: no ${key} after offset ${from}`);
			text = text.slice(0, m.index) + `"${key}": ${JSON.stringify(value)}` + text.slice(m.index + m[0].length);
			return m.index;
		};
		let cursor = 0;
		let total = 0;
		for (const a of r.attempts as Obj[])
			for (const t of a.trials as Obj[]) {
				const at = text.indexOf(`"trial_dir": ${JSON.stringify(t.trial_dir)}`, cursor);
				if (at < 0) throw new Error(`${file}: trial_dir ${String(t.trial_dir)} not found in order`);
				cursor = at + 1;
				const summaryFile = join(fixtures, t.trial_dir as string, "summary.json");
				if (!existsSync(summaryFile)) {
					if (typeof t.cost_usd === "number") total += t.cost_usd;
					continue;
				}
				const s = readJson(summaryFile);
				setAfter(at, "cost_usd", s.cost_usd as number);
				setAfter(at, "duration_sec", s.duration_sec as number);
				total += s.cost_usd as number;
			}
		setAfter(text.indexOf(`"summary": {`, cursor), "cost_usd", Math.round(total * 1e6) / 1e6);
		writeFileSync(file, text);
	}
}

// ---------------------------------------------------------------------------------------------------------
// The invariants of W4.1 (a regenerated folder against the committed one)
// ---------------------------------------------------------------------------------------------------------

const DECISION_KINDS = new Set(["decision", "notification", "routing"]);
const EFFECT_COUNTS = ["refuse", "defer", "notify", "route", "errors"] as const;

/** Every field path of a JSON value (objects recursed, arrays' elements merged under `[]`). */
function fieldPaths(x: Json, prefix = "", out = new Set<string>()): Set<string> {
	if (Array.isArray(x)) for (const v of x) fieldPaths(v, `${prefix}[]`, out);
	else if (x !== null && typeof x === "object")
		for (const [k, v] of Object.entries(x)) {
			const p = prefix === "" ? k : `${prefix}.${k}`;
			out.add(p);
			fieldPaths(v, p, out);
		}
	return out;
}

const sortedJson = (xs: Json[]) => xs.map((x) => JSON.stringify(x)).sort();
const setDiff = (a: Set<string>, b: Set<string>) => [...a].filter((x) => !b.has(x)).sort();

/** A session file's agent folder and whether its name is `<time>_<session id>.jsonl`. */
const layoutOf = (dir: string) => filesUnder(dir).map((f) => (f.startsWith(`${AGENT_DIR}/sessions/`) ? f.replace(/[^/]+$/, (n) => (SESSION_NAME_RE.test(n.replace(/\.jsonl$/, "")) && n.endsWith(".jsonl") ? "<time>_<id>.jsonl" : n)) : f));

/**
 * The problems of a regenerated fixture folder against the committed one (W4.1): layout; event kinds and their
 * counts; every field of every event kind and of the summary; the rule decisions (kind, rule, value, hook, effect,
 * `also_refused`, `also_deferred`) and the double refusal's counts; every refuse/defer/notify/route/errors count of
 * `by_hook`; validity; the rule errors (rule, hook, code); the identity fields; the resolved rulebook; schema 2.
 * Empty when the regenerated folder keeps them all. Values only a real run fixes (times, ids, costs, tokens, usage,
 * `system_prompt_sha256`, `evaluations`, `allow`, `probe_evaluations`, text) are not compared.
 */
export function fixtureProblems(regenerated: string, committed: string): string[] {
	const p: string[] = [];
	const check = (ok: boolean, what: string) => {
		if (!ok) p.push(what);
	};
	const la = layoutOf(committed);
	const lb = layoutOf(regenerated);
	check(JSON.stringify(la) === JSON.stringify(lb), `layout: committed ${JSON.stringify(la)}, regenerated ${JSON.stringify(lb)}`);
	if (!existsSync(join(regenerated, AGENT_DIR, "forum.jsonl")) || !existsSync(join(committed, AGENT_DIR, "forum.jsonl"))) return p;

	const ea = readLines(join(committed, AGENT_DIR, "forum.jsonl"));
	const eb = readLines(join(regenerated, AGENT_DIR, "forum.jsonl"));
	const sa = readJson(join(committed, AGENT_DIR, "summary.json"));
	const sb = readJson(join(regenerated, AGENT_DIR, "summary.json"));

	// schema 2
	eb.forEach((e, i) => {
		check(e.seq === i + 1, `forum.jsonl line ${i + 1}: seq ${String(e.seq)}`);
		for (const x of eventProblems(e)) p.push(`forum.jsonl seq ${String(e.seq)} (${String(e.kind)}): ${x}`);
	});
	for (const x of summaryProblems(sb)) p.push(`summary.json: ${x}`);

	// event kinds, counts and fields
	const byKind = (es: Obj[]) => {
		const m = new Map<string, Obj[]>();
		for (const e of es) m.set(e.kind as string, [...(m.get(e.kind as string) ?? []), e]);
		return m;
	};
	const ka = byKind(ea);
	const kb = byKind(eb);
	for (const k of new Set([...ka.keys(), ...kb.keys()])) {
		const a = ka.get(k) ?? [];
		const b = kb.get(k) ?? [];
		check(a.length === b.length, `event kind ${k}: ${a.length} committed, ${b.length} regenerated`);
		const fa = new Set<string>();
		const fb = new Set<string>();
		for (const e of a) fieldPaths(e, "", fa);
		for (const e of b) fieldPaths(e, "", fb);
		const lost = setDiff(fa, fb);
		const added = setDiff(fb, fa);
		check(lost.length === 0 && added.length === 0, `event kind ${k}: fields lost ${JSON.stringify(lost)}, added ${JSON.stringify(added)}`);
	}
	const summaryFields = (s: Obj) => {
		const { rules, ...rest } = s;
		const f = fieldPaths(rest as Json);
		for (const [key, r] of Object.entries(rules as Obj)) for (const x of fieldPaths(r)) f.add(`rules.${key}.${x}`);
		return f;
	};
	const sfa = summaryFields(sa);
	const sfb = summaryFields(sb);
	check(setDiff(sfa, sfb).length === 0 && setDiff(sfb, sfa).length === 0, `summary fields: lost ${JSON.stringify(setDiff(sfa, sfb))}, added ${JSON.stringify(setDiff(sfb, sfa))}`);

	// decisions, the double refusal, rule errors
	const decision = (e: Obj): Json => ({ kind: e.kind, rule: e.rule, value: e.value, hook: e.hook, effect: e.effect, also_refused: e.also_refused ?? null, also_deferred: e.also_deferred ?? null });
	const da = sortedJson(ea.filter((e) => DECISION_KINDS.has(e.kind as string)).map(decision));
	const db = sortedJson(eb.filter((e) => DECISION_KINDS.has(e.kind as string)).map(decision));
	check(JSON.stringify(da) === JSON.stringify(db), `rule decisions: committed ${JSON.stringify(da)}, regenerated ${JSON.stringify(db)}`);
	const ruleError = (e: Obj): Json => ({ rule: e.rule, hook: e.hook, code: e.code });
	const ra = sortedJson(ea.filter((e) => e.kind === "rule_error").map(ruleError));
	const rb = sortedJson(eb.filter((e) => e.kind === "rule_error").map(ruleError));
	check(JSON.stringify(ra) === JSON.stringify(rb), `rule errors: committed ${JSON.stringify(ra)}, regenerated ${JSON.stringify(rb)}`);
	const doubles = eb.filter((e) => e.kind === "decision" && Array.isArray(e.also_refused) && e.also_refused.length > 0);
	const doublesA = ea.filter((e) => e.kind === "decision" && Array.isArray(e.also_refused) && e.also_refused.length > 0);
	check(doubles.length === doublesA.length, `double refusals: ${doublesA.length} committed, ${doubles.length} regenerated`);

	// by_hook effect counts
	const rulesA = sa.rules as { [key: string]: Obj };
	const rulesB = sb.rules as { [key: string]: Obj };
	check(JSON.stringify(Object.keys(rulesA).sort()) === JSON.stringify(Object.keys(rulesB).sort()), `summary rules: committed ${Object.keys(rulesA).sort().join(",")}, regenerated ${Object.keys(rulesB).sort().join(",")}`);
	for (const [key, r] of Object.entries(rulesA)) {
		const other = rulesB[key];
		if (other === undefined) continue;
		const ha = r.by_hook as { [hook: string]: Obj };
		const hb = other.by_hook as { [hook: string]: Obj };
		check(JSON.stringify(Object.keys(ha).sort()) === JSON.stringify(Object.keys(hb).sort()), `rules.${key}.by_hook: hooks differ`);
		for (const [hook, c] of Object.entries(ha))
			for (const eff of EFFECT_COUNTS) check(hb[hook]?.[eff] === c[eff], `rules.${key}.by_hook.${hook}.${eff}: committed ${String(c[eff])}, regenerated ${String(hb[hook]?.[eff])}`);
		check(other.errors === r.errors && other.enforcement === r.enforcement, `rules.${key}: errors or enforcement differ`);
	}

	// validity, end, identity, rulebook, models
	for (const f of ["valid", "validity", "infra_reason", "rule_errors", "notifications_dropped", "end_reason", "mode", "rule_mode", "rule_modes", "rulebook", "rulebook_overrides", "version", "models", "repo", "commit_policy", "requests"])
		check(JSON.stringify(sa[f]) === JSON.stringify(sb[f]), `summary.${f}: committed ${JSON.stringify(sa[f])}, regenerated ${JSON.stringify(sb[f])}`);
	const kernelId = (k: Json) => ({ version: (k as Obj).version, sha256: (k as Obj).sha256, api_version: (k as Obj).api_version });
	check(JSON.stringify(kernelId(sa.kernel!)) === JSON.stringify(kernelId(sb.kernel!)), `summary.kernel: committed ${JSON.stringify(kernelId(sa.kernel!))}, regenerated ${JSON.stringify(kernelId(sb.kernel!))}`);
	for (const f of ["version", "kernel", "rulebook", "mode", "schema"]) check(JSON.stringify(ea[0]![f]) === JSON.stringify(eb[0]![f]), `trial_started.${f} differs`);
	return p;
}

// ---------------------------------------------------------------------------------------------------------
// The value report (for the reviewer of a regeneration; not an invariant)
// ---------------------------------------------------------------------------------------------------------

/** Field names whose values only a real run fixes (W4.1), left out of the value report. */
const RUN_VALUES = new Set([
	"at", "started_at", "ended_at", "duration_sec", "created_at", "opened_at", "closed_at", "seq", "message_seq", "tool_call_id", "spawned_by", "session_file", "id",
	"cost_usd", "tokens", "llm_calls", "usage", "system_prompt_sha256", "evaluations", "allow", "probe_evaluations", "max_handler_ms",
	"text", "reason", "message", "summary", "evidence", "note", "question", "title", "goal", "instructions", "closing_summary", "last_text", "text_chars", "chars", "rule_text_chars",
]);

function leaves(x: Json, prefix: string, out: Map<string, string>): void {
	if (Array.isArray(x)) x.forEach((v, i) => leaves(v, `${prefix}[${i}]`, out));
	else if (x !== null && typeof x === "object") {
		for (const [k, v] of Object.entries(x)) if (!RUN_VALUES.has(k)) leaves(v, prefix === "" ? k : `${prefix}.${k}`, out);
	} else out.set(prefix, JSON.stringify(x));
}

/** Values (outside the run values) that differ between the committed and the regenerated folder. */
export function valueReport(regenerated: string, committed: string): string[] {
	const out: string[] = [];
	const cmp = (what: string, a: Json, b: Json) => {
		const la = new Map<string, string>();
		const lb = new Map<string, string>();
		leaves(a, "", la);
		leaves(b, "", lb);
		for (const k of new Set([...la.keys(), ...lb.keys()])) if (la.get(k) !== lb.get(k)) out.push(`${what} ${k}: ${la.get(k) ?? "(absent)"} -> ${lb.get(k) ?? "(absent)"}`);
	};
	cmp("summary.json", readJson(join(committed, AGENT_DIR, "summary.json")), readJson(join(regenerated, AGENT_DIR, "summary.json")));
	// events compared kind by kind, in order within a kind
	const ea = readLines(join(committed, AGENT_DIR, "forum.jsonl"));
	const eb = readLines(join(regenerated, AGENT_DIR, "forum.jsonl"));
	for (const kind of new Set([...ea, ...eb].map((e) => e.kind as string))) {
		const a = ea.filter((e) => e.kind === kind);
		const b = eb.filter((e) => e.kind === kind);
		cmp(`forum.jsonl ${kind}`, a as Json, b as Json);
	}
	return out;
}

// ---------------------------------------------------------------------------------------------------------
// Regeneration
// ---------------------------------------------------------------------------------------------------------

/** Runs both scenarios and builds the three folders under `outDir`, from the templates under `templates`. */
export async function regenerate(outDir: string, templates: string = FIXTURES_DIR): Promise<void> {
	const [decisions, ruleError] = [await runDecisionsScenario(), await runRuleErrorScenario()];
	mkdirSync(outDir, { recursive: true });
	// read every template before anything is replaced (outDir may be the templates folder)
	const staged = tempDir("decorum-fixture-templates-");
	for (const n of REGENERATED) cpSync(join(templates, n), join(staged, n), { recursive: true });
	buildFixtureFolder(decisions, join(staged, "trial-decisions"), join(outDir, "trial-decisions"));
	buildFixtureFolder(ruleError, join(staged, "trial-rule-error"), join(outDir, "trial-rule-error"));
	buildFailedFolder(join(outDir, "trial-decisions"), join(staged, "trial-failed"), join(outDir, "trial-failed"));
}

async function main(argv: string[]): Promise<number> {
	const cmd = argv[0];
	if (cmd !== "write" && cmd !== "check") {
		console.error("usage: node --import ./test/isolate-git.ts test/fixture-trials.ts write [--out <fixtures folder>] | check");
		return 2;
	}
	const i = argv.indexOf("--out");
	const fixtures = i >= 0 ? argv[i + 1]! : FIXTURES_DIR;
	const out = tempDir("decorum-fixture-trials-");
	await regenerate(out);
	let problems = 0;
	for (const n of REGENERATED) {
		const committed = join(FIXTURES_DIR, n);
		const ps = fixtureProblems(join(out, n), committed);
		problems += ps.length;
		console.log(`== ${n}: ${ps.length} invariant problem(s)`);
		for (const x of ps) console.log(`   ${x}`);
		const vs = valueReport(join(out, n), committed);
		console.log(`   ${vs.length} value(s) outside the run values differ from the committed folder`);
		for (const x of vs) console.log(`   ${x}`);
	}
	if (cmd === "write") {
		for (const n of REGENERATED) {
			rmSync(join(fixtures, n), { recursive: true, force: true });
			cpSync(join(out, n), join(fixtures, n), { recursive: true });
		}
		updateResultsFixtures(fixtures);
		console.log(`wrote ${REGENERATED.join(", ")} and the results fixtures' trial rows to ${fixtures}`);
		return 0;
	}
	return problems === 0 ? 0 : 1;
}

if (import.meta.main ?? process.argv[1] === import.meta.filename) process.exitCode = await main(process.argv.slice(2));
