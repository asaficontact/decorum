// Templates and base content (P1 04 sections 2 to 4; W2.1, W2.2, W2.4, W2.5, W4.17; tests Q-M4-18, Q-M4-19 (E's
// part), Q-M4-6 (the guide is byte-identical under every rule mode), Q-M4-23 (E's part: comparison-mode prompts
// carry no marker), Q-M2-2..6 as folded into Q-M4-18).
//
// Snapshots: test/templates/snapshots/*.md are the rendered prompts, approved in review. After an intended
// change, regenerate them with UPDATE_TEMPLATE_SNAPSHOTS=1 and review the diff.

import assert from "node:assert/strict";
import { cpSync, existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import type { RulebookView, RuleValue } from "../src/api.ts";
import { AGENT_MARKER_RE, agentMarker, LEAD, LEAD_MARKER_RE, leadMarker, MANAGER } from "../src/constants.ts";
import {
	buildReferenceGuideContext,
	digestLine,
	FORUM_TOOLS,
	type GuideOption,
	type GuideSource,
	limitsText,
	managerPromptContext,
	memberPromptContext,
	type PromptVersion,
	referenceGuide,
	renderBrief,
	renderDigest,
	renderLead,
	renderManager,
	renderManagerSentBack,
	renderMember,
	renderNudge,
	renderReferenceGuide,
	renderRefusal,
	renderSubagent,
	SHELL_EDIT_DETECTION_SENTENCE,
} from "../src/prompts.ts";
import { ENFORCE_ALL, loadRegistry, readRulebookView, type RoleCard, valuesOfSpec } from "../src/registry.ts";
import { loadRuleFile, type SandboxRule } from "../src/sandbox.ts";
import { assertContext, checkValue, parseHeader, PROMPTS_DIR, TemplateEnv, type TemplateHeader } from "../src/templates.ts";
import { findReserved, loadReservedPhrases, parseRoleCard, scanTemplate } from "./templates/check.ts";

const KERNEL = join(import.meta.dirname, "..");
const DECORUM = join(KERNEL, "..");
const VERSION = join(DECORUM, "versions", "v000-base");
const FIXTURES = join(import.meta.dirname, "fixtures", "templates");
const SNAPSHOTS = join(import.meta.dirname, "templates", "snapshots");
const UPDATE = process.env.UPDATE_TEMPLATE_SNAPSHOTS === "1";

// lead.md.j2 and subagent.md.j2 are lead mode's (Evolver_prompt PLAN 2.2, 2.4); the same header, fixture, snapshot and C-4 checks apply.
const TEMPLATES = ["brief", "digest", "lead", "manager", "manager_sent_back", "member", "nudge", "reference_guide", "refusal", "subagent"].map((s) => `${s}.md.j2`);
const PHRASES = loadReservedPhrases(join(import.meta.dirname, "reserved_phrases.txt"));
const env = new TemplateEnv(PROMPTS_DIR);
const text = (f: string) => readFileSync(join(PROMPTS_DIR, f), "utf8");
const fixture = (f: string): Record<string, unknown> => JSON.parse(readFileSync(join(FIXTURES, f.replace(/\.md\.j2$/, ".json")), "utf8"));

function snapshot(name: string, out: string): void {
	const file = join(SNAPSHOTS, `${name}.md`);
	if (UPDATE || !existsSync(file)) {
		if (!UPDATE) assert.fail(`no snapshot ${file}: run with UPDATE_TEMPLATE_SNAPSHOTS=1 and review it`);
		writeFileSync(file, `${out}\n`);
		return;
	}
	assert.equal(`${out}\n`, readFileSync(file, "utf8"), `snapshot ${name} differs (UPDATE_TEMPLATE_SNAPSHOTS=1 to accept after review)`);
}

function whitespaceProblems(out: string): string[] {
	const p: string[] = [];
	if (/undefined|\[object Object\]/.test(out)) p.push('contains "undefined" or "[object Object]"');
	if (/\n{3,}/.test(out)) p.push("has runs of blank lines");
	if (/[ \t]+\n/.test(out)) p.push("has trailing spaces");
	return p;
}

// ---------------------------------------------------------------------------------------------------------------
// The version as the reference guide sees it: the real v000-base rules and rulebook; kernel options as stand-ins
// with the sentences proposed in the fixture (options.ts, stream A, owns the real ones).

const rules: SandboxRule[] = [...loadRegistry(VERSION, loadRuleFile).rules];
const baseRulebook: RulebookView = readRulebookView(join(VERSION, "rulebook.yaml"));
const n = (v: RuleValue) => Number(v);
const OPTIONS: GuideOption[] = [
	{ key: "workspace", describe: { shared: "Workspace: every agent works in the one shared checkout of the task.", isolated: "Workspace: each member works in its own git worktree and branch; the manager merges them." } },
	{ key: "team.spawn", describe: { on_assign: "Starting members: a member starts when its first task starts.", upfront: "Starting members: every member of the plan starts when the plan is accepted." } },
	{ key: "member.idle_turns", describe: (v) => `Idle turns: when a member ends ${n(v)} turns in a row with its task in progress, the kernel marks the task stalled, tells the manager and frees the member.` },
	{ key: "request.timeout_sec", describe: (v) => `Requests: a request the manager has not answered within ${n(v)} seconds expires.` },
	{ key: "auto_open", describe: { true: "Opening: the kernel opens one thread of this type at the start, owned by the manager.", false: "Opening: threads of this type are opened with open_thread or in the plan." } },
	{ key: "auto_join", describe: { true: "Members: every member joins the open threads of this type when it starts.", false: "Members: no one is added to threads of this type automatically." } },
];
const source = (rb: RulebookView = baseRulebook, extra: Partial<GuideSource> = {}): GuideSource => ({ rulebook: rb, registry: { rules }, options: OPTIONS, ...extra });
const withForum = (rb: RulebookView, key: string, value: RuleValue): RulebookView => ({ ...rb, forum: { ...rb.forum, [key]: value } });

function readCards(): Map<string, RoleCard> {
	const cards = new Map<string, RoleCard>();
	for (const f of readdirSync(join(VERSION, "team")).sort()) {
		const { card, errors } = parseRoleCard(readFileSync(join(VERSION, "team", f), "utf8"), f.slice(0, -3), Object.keys(baseRulebook.thread_types));
		assert.deepEqual(errors, [], f);
		cards.set(card!.name!, { name: card!.name!, when_to_use: card!.when_to_use!, tools: card!.tools as RoleCard["tools"], thread_types: card!.thread_types!, body: card!.body! });
	}
	return cards;
}
const version: PromptVersion = {
	rulebook: baseRulebook,
	roleCards: readCards(),
	playbook: { manager: readFileSync(join(VERSION, "playbook", "manager.md"), "utf8"), member: readFileSync(join(VERSION, "playbook", "member.md"), "utf8") },
};

// ---------------------------------------------------------------------------------------------------------------
// TP-3: the static contract

test("TP-3: decorum/prompts holds the ten templates and a README, nothing else", () => {
	assert.deepEqual(readdirSync(PROMPTS_DIR).sort(), ["README.md", ...TEMPLATES].sort());
});

test("TP-3: every template's header parses and names the file; every used variable is declared and every declared one used (TP-1 subset)", () => {
	for (const f of TEMPLATES) {
		const h = parseHeader(text(f));
		assert.deepEqual(h.errors, [], f);
		assert.equal(h.name, f);
		assert.deepEqual(scanTemplate(text(f), h).errors, [], f);
	}
});

test("TP-3: the static scan catches an undeclared variable, an unused one, an undeclared field, include and a foreign filter", () => {
	const t = (body: string, vars = "@var a: {x: string} -- A.\n@var b: string -- B.") => {
		const src = `{#\ndecorum-template: t.md.j2\n${vars}\n-#}\n${body}`;
		return scanTemplate(src, parseHeader(src)).errors.join("\n");
	};
	assert.equal(t("{{ a.x }} {{ b }}"), "");
	assert.match(t("{{ a.x }} {{ b }} {{ c }}"), /"c" is used but not declared/);
	assert.match(t("{{ a.x }}"), /"b" is declared but never used/);
	assert.match(t("{{ a.y }} {{ b }}"), /field "y" is not declared/);
	assert.match(t('{% include "x.md.j2" %}{{ a.x }}{{ b }}'), /include/);
	assert.match(t("{{ a.x | upper }}{{ b }}"), /filter "upper"/);
	assert.match(t("{% for b in a %}{% endfor %}{{ a.x }}{{ b }}"), /shadows a declared variable/);
});

test("TP-3: each fixture context has exactly the declared keys with values of the declared types", () => {
	for (const f of TEMPLATES) {
		const h = parseHeader(text(f));
		const ctx = fixture(f);
		assertContext(f, h, ctx);
		for (const [name, v] of h.vars) assert.deepEqual(checkValue(v.type, ctx[name], name), [], `${f} ${name}`);
	}
});

test("Q-M4-18 (TP-2, TP-3): a missing, extra or mistyped variable throws before rendering and names it, also where only if/for read it", () => {
	for (const f of TEMPLATES) {
		const h: TemplateHeader = env.header(f);
		const ctx = fixture(f);
		for (const name of h.vars.keys()) {
			const partial = { ...ctx };
			delete partial[name];
			assert.throws(() => env.render(f, partial), (e: Error) => e.message.includes(`missing variable "${name}"`), `${f} without ${name}`);
		}
		assert.throws(() => env.render(f, { ...ctx, extra_key: 1 }), /variable "extra_key" is not declared/);
	}
	// fields read only inside if/for: nunjucks would render these without complaint
	const brief = fixture("brief.md.j2") as { task: Record<string, unknown> };
	const noDeps = { ...brief, task: { ...brief.task } };
	delete noDeps.task.depends_on;
	assert.throws(() => env.render("brief.md.j2", noDeps), /variable "task".*task\.depends_on: missing/);
	assert.throws(() => env.render("digest.md.j2", { lines: ["x"] }), /missing variable "status"/);
	assert.throws(() => env.render("nudge.md.j2", { task: { id: "K1", title: "t" }, consecutive: "1" }), /"consecutive".*expected an integer/);
	assert.throws(() => env.render("member.md.j2", { ...fixture("member.md.j2"), persona: undefined }), /"persona"/);
});

// ---------------------------------------------------------------------------------------------------------------
// Rendering: fixtures, branches, snapshots

const VARIANTS: [string, string, (c: Record<string, unknown>) => Record<string, unknown>][] = [
	["member.md.j2", "member.isolated-no-card", () => ({ persona: null, role_card: null, branch: "decorum/m3", cwd: "/work/worktrees/m3", playbook: "" })],
	["member.md.j2", "member.leave", () => ({ commit_policy: "leave" })],
	["manager.md.j2", "manager.leave-no-cards", () => ({ commit_policy: "leave", playbook: "", role_cards: [] })],
	["reference_guide.md.j2", "reference_guide.no-sentences-norms", (c) => ({ forum_rules: (c.forum_rules as object[]).map((r) => ({ ...r, sentence: null })), norms: "Be brief.", limits_of_enforcement: [] })],
	["digest.md.j2", "digest.one-line", (c) => ({ lines: (c.lines as string[]).slice(0, 1), status: null })],
	["brief.md.j2", "brief.no-thread", (c) => ({ thread: null, collaborators: ["m2", "m4"], task: { ...(c.task as object), files: [], labels: [], depends_on: [] } })],
	["lead.md.j2", "lead.small-no-roles", () => ({ max_subagents: 2, max_live: 1, roles: [], playbook: "" })],
	["subagent.md.j2", "subagent.no-role", () => ({ role: null, playbook: "" })],
];

test("Q-M4-18: every template renders its fixture and the other branches cleanly; snapshots approved in review", () => {
	for (const f of TEMPLATES) {
		const out = env.render(f, fixture(f));
		assert.deepEqual(whitespaceProblems(out), [], f);
		snapshot(f.replace(".md.j2", ""), out);
	}
	for (const [f, name, over] of VARIANTS) {
		const ctx = fixture(f);
		const out = env.render(f, { ...ctx, ...over(ctx) });
		assert.deepEqual(whitespaceProblems(out), [], name);
		snapshot(name, out);
	}
});

test("render functions: refusal (T-2), sent back (H-2), nudge (H-10), brief, digest", () => {
	const refusal = renderRefusal({ rule: "manager.edits", reason: "Assign the change to a member." });
	assert.equal(refusal, "Refused by the rulebook (manager.edits): Assign the change to a member.");
	const back = renderManagerSentBack({ reason: refusal });
	assert.ok(back.startsWith("[rulebook] You ended your turn, but the trial did not end.\nRefused by the rulebook (manager.edits): "));
	assert.match(renderNudge({ task: { id: "K2", title: "Tests" }, consecutive: 2 }), /^\[kernel\] .*task K2 \("Tests"\).*idle turn 2 in a row/);
	const brief = renderBrief(fixture("brief.md.j2") as never);
	assert.ok(brief.startsWith("[brief] Task K3: Document --format\n\nYou own this task. Its thread is T2 (work)."));
	assert.ok(brief.endsWith("close_task(K3, summary, evidence)."));
	assert.equal(renderDigest({ lines: ["[T2] m1: hi"], status: null }), "[forum] New message:\n[T2] m1: hi");
	assert.equal(renderDigest({ lines: ["a", "b"], status: "Members: m1 idle." }), "[forum] 2 new messages:\na\nb\n\nMembers: m1 idle.");
	assert.throws(() => renderDigest({ lines: [], status: null }), /lines is empty/);
});

test("digest lines (04 section 1.5)", () => {
	assert.equal(digestLine.post("T2", "m1", "hello"), "[T2] m1: hello");
	assert.equal(digestLine.taskAssigned("K3", "manager"), "[K3] assigned to you by manager");
	assert.equal(digestLine.taskClosed("K3", "m1", "done"), "[K3] closed by m1: done");
	assert.equal(digestLine.taskClosed("K3", "m1", "done", "pytest -q -> 3 passed"), "[K3] closed by m1: done\nEvidence: pytest -q -> 3 passed");
	assert.equal(digestLine.taskStalled("K3", "m2", "thinking"), "[K3] m2 stopped without closing it: thinking");
	assert.equal(digestLine.taskReopened("K3", "manager", "R2 missing"), "[K3] reopened by manager: R2 missing");
	assert.equal(digestLine.request("R1", "m2", "close K3", "task.close"), "[R1] m2 asks to close K3. Rule: task.close. Answer with decide.");
	assert.equal(digestLine.requestApproved("R1", "manager"), "[R1] approved by manager");
	assert.equal(digestLine.requestRejected("R1", "not yet"), "[R1] rejected: not yet");
	assert.equal(digestLine.requestRejected("R1"), "[R1] rejected");
	assert.equal(digestLine.requestExpired("R1"), "[R1] expired");
	assert.equal(digestLine.requestApprovedThenRefused("R1", "team full"), "[R1] approved, then refused: team full");
	assert.equal(digestLine.notification("member.idle", "m2 is idle"), "[rule member.idle] m2 is idle");
	assert.equal(digestLine.threadClosed("T2", "manager", "merged"), "[T2] closed by manager: merged");
	assert.equal(digestLine.mentionWithoutRead("T4"), "You were mentioned in T4, which you may not read.");
});

// ---------------------------------------------------------------------------------------------------------------
// TP-10: the marker; comparison modes carry none

test("TP-10 (W2.4): the manager and member prompts end with the marker line, found anywhere by AGENT_MARKER_RE", () => {
	const m = renderManager(fixture("manager.md.j2") as never);
	assert.ok(m.endsWith(`\n${agentMarker(MANAGER, "manager")}`));
	const mem = renderMember(fixture("member.md.j2") as never);
	assert.ok(mem.endsWith(`\n${agentMarker("m3", "member")}`));
	const found = AGENT_MARKER_RE.exec(`pi's prompt\n${mem}\n\nText pi appends after it.`);
	assert.deepEqual([found?.[1], found?.[2]], ["m3", "member"]);
	assert.deepEqual(AGENT_MARKER_RE.exec(m)?.slice(1), ["manager", "manager"]);
	// a template that lost its marker is refused
	const dir = mkdtempSync(join(tmpdir(), "decorum-templates-"));
	try {
		cpSync(PROMPTS_DIR, dir, { recursive: true });
		const f = join(dir, "manager.md.j2");
		writeFileSync(f, readFileSync(f, "utf8").replace("<!-- decorum-agent: manager role: manager -->", ""));
		assert.throws(() => renderManager(fixture("manager.md.j2") as never, new TemplateEnv(dir)), /marker line/);
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

test("lead mode (PLAN 2.2, 2.4): the lead and subagent prompts end with the lead-mode marker, which AGENT_MARKER_RE never matches", () => {
	const lead = renderLead(fixture("lead.md.j2") as never);
	assert.ok(lead.endsWith(`\n${leadMarker(LEAD, "lead")}`));
	assert.ok(lead.includes("up to 6 subagents in this trial, and up to 4 may run at once"));
	assert.ok(lead.includes("Use 3 to 6 subagents whenever they help"));
	assert.ok(lead.includes("- reviewer: A finished change should be read by someone who did not write it. (no edit or write tool)"));
	assert.ok(lead.includes("\n\n# How to lead this task\n\nYou own the result.\n\n<!--"), "playbook/lead.md verbatim, after the frame");
	const sub = renderSubagent(fixture("subagent.md.j2") as never);
	assert.ok(sub.endsWith(`\n${leadMarker("sub-2", "subagent")}`));
	assert.deepEqual(LEAD_MARKER_RE.exec(`pi's prompt\n${sub}\n\nmore`)?.slice(1), ["sub-2", "subagent"]);
	assert.deepEqual(LEAD_MARKER_RE.exec(lead)?.slice(1), ["lead", "lead"]);
	assert.equal(AGENT_MARKER_RE.exec(lead), null);
	assert.equal(AGENT_MARKER_RE.exec(sub), null);
	assert.equal(LEAD_MARKER_RE.exec(renderManager(fixture("manager.md.j2") as never)), null);
});

test("Q-M4-23 (E's part): comparison-mode prompts carry no marker and the authority name is unchanged", async () => {
	for (const f of readdirSync(join(KERNEL, "src", "modes"))) assert.ok(!readFileSync(join(KERNEL, "src", "modes", f), "utf8").includes("decorum-agent"), f);
	const { AUTHORITY } = await import("../src/prompts.ts");
	assert.equal(AUTHORITY, "authority");
});

// ---------------------------------------------------------------------------------------------------------------
// The reference guide (TP-5, TP-7; Q-M4-18, Q-M4-6)

test("Q-M4-18: the base-1 guide lists every active key exactly once, with its value, enforcement class and sentence", () => {
	const ctx = buildReferenceGuideContext(source());
	const guide = renderReferenceGuide(ctx);
	assert.deepEqual(whitespaceProblems(guide), []);
	const forumKeys = Object.keys(baseRulebook.forum);
	assert.deepEqual(
		ctx.forum_rules.map((r) => r.key),
		forumKeys,
	);
	for (const r of rules) if (r.info.scope.includes("forum")) assert.ok(forumKeys.includes(r.info.key), r.info.key);
	for (const r of ctx.forum_rules) {
		const occurrences = guide.split(`- \`${r.key}\` = `).length - 1;
		assert.equal(occurrences, 1, `${r.key} appears ${occurrences} times among the forum rules`);
		assert.ok(guide.includes(`- \`${r.key}\` = ${r.value} [${r.enforcement}] ${r.sentence}`), r.key);
	}
	for (const t of ctx.thread_types) {
		const block = guide.split(`### ${t.name}\n`)[1]!.split("\n### ")[0]!;
		for (const r of t.rules) assert.equal(block.split(`- \`${r.key}\` = `).length - 1, 1, `${t.name}.${r.key}`);
		const typeOnly = rules.filter((r) => !r.info.scope.includes("forum")).map((r) => r.info.key);
		for (const k of [...typeOnly, "auto_open", "auto_join"]) assert.ok(t.rules.some((r) => r.key === k), `${t.name} lists ${k}`);
	}
	const rule = (k: string) => rules.find((r) => r.info.key === k)!;
	assert.equal(ctx.forum_rules.find((r) => r.key === "member.idle")!.enforcement, rule("member.idle").info.enforcement);
	assert.equal(ctx.forum_rules.find((r) => r.key === "workspace")!.enforcement, "kernel");
	for (const cls of ["prevented", "detected", "prompt", "kernel"]) assert.ok(guide.includes(`- ${cls}: `), `explains ${cls}`);
	assert.ok(guide.includes("## Limits of enforcement\n\nRules see the forum tools and the file tools write and edit before they act"));
	assert.ok(guide.includes("A shell command run with bash is not checked before it runs"));
	assert.ok(guide.includes("The trial stops when it has spent $10 on model calls or run for 9000 seconds, whichever comes first."));
	assert.ok(!guide.includes("merge_member"), "no merge tool in a shared workspace");
	assert.ok(!guide.includes("## Norms"), "empty norms are left out");
	snapshot("base-1.reference_guide", guide);
});

test("Q-M4-18: the guide changes when a value changes; tools follow the workspace; extras and limits", () => {
	const base = referenceGuide(source());
	const fewer = referenceGuide(source(withForum(baseRulebook, "team.max", 4)));
	assert.notEqual(fewer, base);
	assert.ok(fewer.includes("- `team.max` = 4 [prevented]"));
	const close = referenceGuide(source(withForum(baseRulebook, "task.close", "evidence")));
	assert.ok(close.includes(`- \`task.close\` = evidence [prevented] ${rules.find((r) => r.info.key === "task.close")!.describe("evidence")}`));
	const work = baseRulebook.thread_types["work"]!;
	const notify = referenceGuide(source({ ...baseRulebook, thread_types: { ...baseRulebook.thread_types, work: { ...work, "thread.notify": "digest" } } }));
	assert.notEqual(notify, base);
	const iso = buildReferenceGuideContext(source(withForum(baseRulebook, "workspace", "isolated")));
	assert.deepEqual(iso.tools.map((t) => t.name), FORUM_TOOLS.map((t) => t.name));
	assert.ok(referenceGuide(source(withForum(baseRulebook, "workspace", "isolated"))).includes("- merge_member(member) [manager only]: "));
	const extra = referenceGuide(source(baseRulebook, { limitsOfEnforcement: [SHELL_EDIT_DETECTION_SENTENCE], limits: { usd_per_trial: 2, wall_clock_sec: null } }));
	assert.ok(extra.includes(`it can read the trial's trace. ${SHELL_EDIT_DETECTION_SENTENCE}\n`));
	assert.ok(extra.includes("## Limits\n\nThe trial stops when it has spent $2 on model calls."));
	assert.ok(referenceGuide(source({ ...baseRulebook, norms: "Prefer small diffs.\n" })).endsWith("## Norms\n\nPrefer small diffs."));
	assert.equal(limitsText({ usd_per_trial: null, wall_clock_sec: 60 }), "The trial stops when it has run for 60 seconds.");
	assert.equal(limitsText({ usd_per_trial: null, wall_clock_sec: null }), "The trial has no spend or time limit.");
});

test("the guide refuses a rulebook that is not complete or names an unknown key", () => {
	const { "team.min": _omit, ...forum } = baseRulebook.forum;
	assert.throws(() => buildReferenceGuideContext(source({ ...baseRulebook, forum })), /forum\.team\.min is missing/);
	assert.throws(() => buildReferenceGuideContext(source(withForum(baseRulebook, "team.size", 3))), /forum\.team\.size is neither a rule nor a kernel option/);
	const { "thread.join": _j, ...work } = baseRulebook.thread_types["work"]!;
	assert.throws(() => buildReferenceGuideContext(source({ ...baseRulebook, thread_types: { ...baseRulebook.thread_types, work: work as never } })), /thread_types\.work\.thread\.join is missing/);
});

test("the guide's tool lines are the fixture's (the kernel owns them; 04 section 1)", () => {
	const ctx = buildReferenceGuideContext(source());
	assert.deepEqual(ctx.tools, (fixture("reference_guide.md.j2") as { tools: unknown }).tools);
});

test("Q-M4-6 (E's part): the guide is byte-identical under every rule mode (it is built from the version, not the modes)", () => {
	const modes = [
		ENFORCE_ALL,
		{ rule_mode: "describe_only" as const, rule_modes: Object.fromEntries(rules.map((r) => [r.info.key, "describe_only" as const])) },
		{ rule_mode: "per_rule" as const, rule_modes: { "task.close": "describe_only" as const } },
	];
	const guides = modes.map((ruleModes) => referenceGuide({ ...source(), ...{ ruleModes } } as GuideSource));
	assert.equal(new Set(guides).size, 1);
});

// ---------------------------------------------------------------------------------------------------------------
// The full prompts as agents see them

test("Q-M4-18: the base-1 manager and member prompts, with the real playbook and guide (snapshots)", () => {
	const guide = referenceGuide(source());
	const manager = renderManager(managerPromptContext(version, { repo: "/app", memberModel: "anthropic/claude-sonnet-4-5", commitPolicy: "commit", referenceGuide: guide }));
	assert.ok(manager.includes("The thread types of this rulebook are: general, work."));
	assert.ok(manager.includes("- implementer: The change is code to write or fix.\n- investigator: "));
	assert.ok(manager.includes("# How you run a task\n"));
	assert.deepEqual(whitespaceProblems(manager), []);
	snapshot("base-1.manager", manager);
	const member = renderMember(memberPromptContext(version, { name: "m3", persona: null, roleCard: "tester", cwd: "/app", branch: null, commitPolicy: "commit", referenceGuide: guide }));
	assert.ok(member.includes(`Persona: ${version.roleCards.get("tester")!.body}`));
	assert.ok(member.includes("Role card: tester (tools: inherit)."));
	assert.deepEqual(whitespaceProblems(member), []);
	snapshot("base-1.member", member);
});

test("C-7: the plan's persona wins over the card's body; no card and no persona gives none; an unknown card throws", () => {
	const o = { name: "m1", cwd: "/app", branch: null, commitPolicy: "commit" as const, referenceGuide: "# Reference guide" };
	assert.equal(memberPromptContext(version, { ...o, persona: "A Go expert.", roleCard: "reviewer" }).persona, "A Go expert.");
	assert.deepEqual(memberPromptContext(version, { ...o, persona: "A Go expert.", roleCard: "reviewer" }).role_card, { name: "reviewer", tools: "no_edit" });
	const bare = memberPromptContext(version, { ...o, persona: null, roleCard: null });
	assert.equal(bare.persona, null);
	assert.equal(bare.role_card, null);
	assert.throws(() => memberPromptContext(version, { ...o, persona: null, roleCard: "architect" }), /unknown role card "architect"/);
	const mctx = managerPromptContext(version, { repo: "/app", memberModel: "x", commitPolicy: "leave", referenceGuide: "g" });
	assert.deepEqual(mctx.role_cards.map((c) => c.name), ["implementer", "investigator", "reviewer", "tester"]);
	assert.deepEqual(mctx.thread_types, [{ name: "general" }, { name: "work" }]);
	assert.ok(!mctx.playbook.endsWith("\n"));
});

// ---------------------------------------------------------------------------------------------------------------
// Base content (C-1 to C-8; Q-M4-19, E's part)

test("C-4 (Q-M4-18, Q-M4-19): no reserved policy phrase in the templates, the playbook or the role cards", () => {
	assert.ok(PHRASES.length >= 9 && PHRASES.includes("at most") && PHRASES.includes("only the manager"));
	const files: string[] = TEMPLATES.map((f) => join(PROMPTS_DIR, f));
	const walk = (d: string) => {
		for (const e of readdirSync(d, { withFileTypes: true })) e.isDirectory() ? walk(join(d, e.name)) : files.push(join(d, e.name));
	};
	walk(join(VERSION, "playbook"));
	walk(join(VERSION, "team"));
	assert.ok(files.some((f) => f.endsWith("examples/three-task-plan.md")));
	for (const f of files) assert.deepEqual(findReserved(readFileSync(f, "utf8"), PHRASES), [], f);
	assert.deepEqual(findReserved("You may NOT\n  write here, at   most twice.", PHRASES), ["may not write", "at most"]);
});

test("C-4 (Q-M4-19, E's part): no rule's describe sentence is copied into the templates, the playbook or the role cards", () => {
	const fixed = [...TEMPLATES.map((f) => text(f)), version.playbook.manager, version.playbook.member, ...[...version.roleCards.values()].map((c) => `${c.when_to_use}\n${c.body}`)]
		.join("\n")
		.replace(/\s+/g, " ");
	let checked = 0;
	for (const r of rules)
		for (const v of valuesOfSpec(r.info.value, r.info.default)) {
			const sentence = r.describe(v).replace(/\s+/g, " ");
			checked++;
			assert.ok(!fixed.includes(sentence), `${r.info.key}=${String(v)}: "${sentence}" appears in fixed text`);
			// nor its policy clause (the text after "Topic: ")
			const clause = sentence.slice(sentence.indexOf(": ") + 2);
			assert.ok(clause.length < 25 || !fixed.includes(clause), `${r.info.key}=${String(v)}: "${clause}" appears in fixed text`);
		}
	assert.ok(checked >= 19, `${checked} sentences checked`);
});

test("C-1..C-3: the playbook has manager.md, member.md and two worked examples", () => {
	assert.ok(version.playbook.manager.startsWith("# How you run a task"));
	assert.ok(version.playbook.member.startsWith("# How you work"));
	assert.deepEqual(readdirSync(join(VERSION, "playbook", "examples")).sort(), ["single-task-plan.md", "three-task-plan.md"]);
});

test("C-5, C-6, C-8 (Q-M4-19, E's part): the four base role cards parse, with no_edit for reviewer and investigator and no thread types", () => {
	const cards = version.roleCards;
	assert.deepEqual([...cards.keys()], ["implementer", "investigator", "reviewer", "tester"]);
	assert.deepEqual(
		[...cards.values()].map((c) => c.tools),
		["inherit", "no_edit", "no_edit", "inherit"],
	);
	// thread_types is advice the manager never sees; left empty so a version that renames a thread type still loads
	for (const c of cards.values()) assert.deepEqual(c.thread_types, [], c.name);
	const card = (front: string) => parseRoleCard(`---\n${front}\n---\nPersona.\n`, "x", ["general", "work"]).errors.join("\n");
	assert.equal(card("name: x\nwhen_to_use: w\ntools: inherit\nthread_types: [work]"), "");
	assert.match(card("name: x\nwhen_to_use: w\ntools: read_only\nthread_types: []"), /tools "read_only"/);
	assert.match(card("name: x\nwhen_to_use: w\ntools: inherit\nthread_types: [design]"), /unknown thread type "design"/);
	assert.match(card("name: x\nwhen_to_use: w\ntools: inherit"), /missing key "thread_types"/);
	assert.match(parseRoleCard("no front matter", "x", null).errors.join(), /no front matter/);
});
