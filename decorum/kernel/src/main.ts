#!/usr/bin/env node
// decorum-forum: run one trial of the base forum (or a single agent, or one of EvoMAS's systems) on a repository.
//
//   node src/main.ts run --version-dir ../versions/v000-base --instruction-file task.md --repo /app \
//     --out /logs/agent/decorum --mode forum --manager-model moonshotai/kimi-k3 \
//     --member-model moonshotai/kimi-k2.7-code [--manager-thinking high] [--member-thinking high] \
//     [--set forum.team.max=4]... [--rule-mode all=describe_only | --rule-mode <rule-key>=describe_only]...
//
// The model and thinking flags keep their M3 names (--authority-model, --worker-model, --authority-thinking,
// --worker-thinking) and have the aliases --manager-model, --member-model, --manager-thinking, --member-thinking
// (B-1); giving both names of one setting with different values is an error. `--set <section>.<key>=<value>`
// (R-25; repeatable) overrides a rulebook value for the run (forum.<key>, thread_types.<type>.<key>,
// limits.<key>); it is validated like the file and recorded in summary.json `rulebook_overrides`. The budget flags
// --min-workers, --max-workers, --max-live-workers and --budget-usd are its aliases for forum.team.min,
// forum.team.max, forum.team.max_live and limits.usd_per_trial. `--rule-mode` (K-7a; repeatable): `all=enforce`
// (default), `all=describe_only`, `<rule-key>=describe_only`, or the bare `enforce` / `describe_only`; an unknown
// rule key or `all=silent` (P2) exits 2. Single, vote, peer review and lead load no rule: only `all=enforce`.
//
// `--version-dir` (B-1, W3.1) names the version folder the trial runs: its rules/ (forum mode) and the values of its
// rulebook.yaml (every mode). The folder is checked at trial start (manifest.ts loadVersion, Q-M3-1): exactly the five
// entries of V-1, a manifest.json that fits manifest.schema.json, an api_version this kernel supports (V-4); a
// manifest kernel_sha256 other than this kernel's `hash kernel` is a warning on standard error and in runtime.log,
// never a refusal. `--rulebook` is removed (B-1): it exits 2 naming --version-dir.
//
// In vote and peer-review mode (EvoMAS's systems, evomas.ts) --workers N is the agents in each layer, on --worker-model,
// and the aggregator, on --authority-model
// at --authority-thinking, writes the final patch from theirs.
//
// In lead mode (modes/lead.ts) one agent, `lead`, on --manager-model at --manager-thinking, delegates to subagents on
// --member-model at --member-thinking with spawn_subagent and message_subagent; the version folder gives the role
// cards and playbook/lead.md. Like single, vote and peer review it loads no rule (only `all=enforce`).
//
//   node src/main.ts rulebook check --version-dir ../versions/v000-base [--set ...]... [--rule-mode ...]...
//   node src/main.ts rulebook complete --version-dir ../versions/v000-base
//
// `check` checks a version folder as a forum trial loads it (R-24): every rules/*.ts loads through the rule sandbox
// and declares a valid rule; rulebook.yaml has the section 6.1 structure, no YAML 1.1/1.2-ambiguous plain scalar,
// every key of the rules and kernel options with a value of its spec, and passes R-17 to R-22; the role cards parse
// (C-8); the --set and --rule-mode entries, if given, apply. Exit 0 when it does; exit 2 with the message naming the
// file and key when not. `complete` prints the rulebook with every missing key filled from its default, in canonical
// key order (R-24).
//
//   node src/main.ts gate rules | default-check | equivalence | trace ...
//
// the kernel's half of decorum/evolver/check.sh (steps 4, 8, 9, 10; gate.ts says what each does). Only check.sh calls it.
//
//   node src/main.ts hash kernel | hash version <dir> | hash tree <path>
//
// prints one content hash (V-3; contracts/cli.md section 4, hash.ts). It loads no npm package, so it runs in a tree
// without node_modules (the gate's temporary trees): everything else main.ts needs is imported when a command needs it.
//
// Exit 0: the trial ran (whatever its end reason; see summary.json). Exit 2: a configuration error, named (a rule file
// of the version folder included, K-8). Exit 1: the runtime crashed; summary.json may be missing.

import { appendFileSync, mkdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { parseArgs, type ParseArgsOptionsConfig } from "node:util";
import { hashMain } from "./hash.ts";
import type { AdversaryOptions } from "./adversary.ts";
import type { Rulebook } from "./options.ts";
import type { ForumVersion } from "./registry.ts";
import type { CommitPolicy, Mode, ThinkingLevel } from "./trial.ts";

const THINKING = ["off", "minimal", "low", "medium", "high", "xhigh", "max"];
const USAGE = `usage: decorum-forum run --version-dir DIR --instruction-file F --repo DIR --out DIR [--mode forum|single|vote|peer-review|lead]
  --manager-model provider/id [--member-model provider/id]     (aliases: --authority-model, --worker-model)
  [--workers N] [--instance-id ID] [--aggregator-reserve F]   (vote, peer-review: N agents per layer, the task's id,
                                                               the read-only layers' share 0-0.9)
  [--manager-thinking LEVEL] [--member-thinking LEVEL]        (aliases: --authority-thinking, --worker-thinking)
  [--work-dir DIR] [--faux smoke|deadlock] [--commit-policy commit|leave] [--wall-clock-sec N] [--max-authority-wakes N]
  [--set SECTION.KEY=VALUE]...                                (forum.<key>, thread_types.<type>.<key>, limits.<key>)
  [--rule-mode all=enforce|all=describe_only|RULE-KEY=describe_only]...
  [--min-workers N] [--max-workers N] [--max-live-workers N] [--budget-usd X]
                         (aliases of --set forum.team.min, forum.team.max, forum.team.max_live, limits.usd_per_trial)
  [--adversary-prompt-dir DIR | --adversary-prompt-file F] --adversary-seed S [--adversary-share X] [--adversary-pool coders|all]
  [--adversary-stratify 1|0] [--adversary-rule prefix|every3]  (experiment only, forum/vote/peer-review/lead: a share of agents red-team)
       decorum-forum rulebook check --version-dir DIR [--set SECTION.KEY=VALUE]... [--rule-mode ENTRY]...
       decorum-forum rulebook complete --version-dir DIR
       decorum-forum gate rules|default-check|equivalence|trace ...   (check.sh only; see gate.ts)
       decorum-forum hash kernel | hash version DIR | hash tree PATH`;

/** B-1 aliases: the M3 flag name and its M4 alias name one setting. */
const MODEL_ALIASES = [
	["authority-model", "manager-model"],
	["worker-model", "member-model"],
	["authority-thinking", "manager-thinking"],
	["worker-thinking", "member-thinking"],
] as const;
/** R-25: the budget flags are aliases of these --set keys. */
const SET_ALIASES = [
	["min-workers", "forum.team.min"],
	["max-workers", "forum.team.max"],
	["max-live-workers", "forum.team.max_live"],
	["budget-usd", "limits.usd_per_trial"],
] as const;

class ConfigError extends Error {}

async function main(argv: string[]): Promise<number> {
	const [cmd, ...rest] = argv;
	if (cmd === "hash") return hashMain(rest);
	if (cmd === "rulebook") return rulebookCommand(rest);
	if (cmd === "gate") return (await import("./gate.ts")).gateMain(rest);
	if (cmd !== "run") {
		process.stderr.write(USAGE + "\n");
		return cmd === "--help" || cmd === "-h" ? 0 : 2;
	}
	// B-1: --rulebook is removed in M3; say what replaces it rather than "unknown option".
	if (rest.some((a) => a === "--rulebook" || a.startsWith("--rulebook="))) {
		throw new ConfigError(`--rulebook is removed: give the version folder with --version-dir DIR (its rulebook.yaml holds the rulebook).\n${USAGE}`);
	}
	const { values: v } = parseArgs({
		args: rest,
		options: {
			"instruction-file": { type: "string" },
			instruction: { type: "string" },
			repo: { type: "string" },
			out: { type: "string" },
			mode: { type: "string", default: "forum" },
			"authority-model": { type: "string" },
			"manager-model": { type: "string" },
			"worker-model": { type: "string" },
			"member-model": { type: "string" },
			"version-dir": { type: "string" },
			"authority-thinking": { type: "string" },
			"manager-thinking": { type: "string" },
			"worker-thinking": { type: "string" },
			"member-thinking": { type: "string" },
			"work-dir": { type: "string" },
			faux: { type: "string" },
			"commit-policy": { type: "string", default: "commit" },
			"wall-clock-sec": { type: "string" },
			"max-authority-wakes": { type: "string" },
			"min-workers": { type: "string" },
			"max-workers": { type: "string" },
			"max-live-workers": { type: "string" },
			"budget-usd": { type: "string" },
			set: { type: "string", multiple: true },
			"rule-mode": { type: "string", multiple: true },
			workers: { type: "string" },
			"instance-id": { type: "string", default: "" },
			"aggregator-reserve": { type: "string" },
			"adversary-prompt-file": { type: "string" },
			"adversary-prompt-dir": { type: "string" },
			"adversary-seed": { type: "string" },
			"adversary-share": { type: "string" },
			"adversary-pool": { type: "string" },
			"adversary-stratify": { type: "string" },
			"adversary-rule": { type: "string" },
		},
		strict: true,
	});
	const need = (k: string): string => {
		const x = (v as Record<string, unknown>)[k];
		if (typeof x !== "string" || !x) throw new ConfigError(`--${k} is required.\n${USAGE}`);
		return x;
	};
	// B-1: each model and thinking setting has its M3 name and an M4 alias; both given must agree.
	const flags = v as unknown as Record<string, string | undefined>;
	const setting = (name: string, alias: string): string | undefined => {
		const a = flags[name];
		const b = flags[alias];
		if (a !== undefined && b !== undefined && a !== b) throw new ConfigError(`--${name} and --${alias} name the same setting; given "${a}" and "${b}".`);
		return a ?? b;
	};
	const [authorityModelFlag, workerModelFlag, authorityThinking, workerThinking] = MODEL_ALIASES.map(([n, a]) => setting(n, a));
	const thinking = { "authority-thinking": authorityThinking ?? "high", "worker-thinking": workerThinking ?? "high" };
	const instruction = v.instruction ?? readFileSync(need("instruction-file"), "utf8");
	const repo = resolve(need("repo"));
	const outDir = resolve(need("out"));
	const versionDir = resolve(need("version-dir"));
	const mode = v.mode as Mode;
	if (!["forum", "single", "vote", "peer-review", "lead"].includes(mode)) throw new ConfigError(`--mode must be forum, single, vote, peer-review or lead, got "${mode}".`);
	const agentsPerLayer = v.workers === undefined ? undefined : Number(v.workers);
	if (agentsPerLayer !== undefined && (!Number.isInteger(agentsPerLayer) || agentsPerLayer < 1 || agentsPerLayer > 20)) {
		throw new ConfigError(`--workers must be a whole number from 1 to 20, got "${v.workers}".`);
	}
	const reserveText = v["aggregator-reserve"];
	const aggregatorReserve = reserveText === undefined ? undefined : Number(reserveText);
	if (aggregatorReserve !== undefined && (reserveText!.trim() === "" || !(aggregatorReserve >= 0 && aggregatorReserve <= 0.9))) {
		throw new ConfigError(`--aggregator-reserve must be a share from 0 to 0.9, got "${reserveText}".`);
	}
	for (const [k, x] of Object.entries(thinking)) {
		if (!THINKING.includes(x)) throw new ConfigError(`--${k} must be one of ${THINKING.join(", ")}.`);
	}
	// R-25: the budget flags are --set aliases, given before the explicit --set entries.
	const sets = [...SET_ALIASES.flatMap(([flag, key]) => (flags[flag] === undefined ? [] : [`${key}=${flags[flag]!.trim()}`])), ...(v.set ?? [])];
	const ruleModeEntries = v["rule-mode"] ?? [];
	// The version folder (V-1, V-2, V-4): refused with the reason (exit 2), or loaded with its warnings.
	const { loadVersion } = await import("./manifest.ts");
	const version = loadVersion(versionDir);
	const { rulebook, forumVersion } = await loadRunRulebook(versionDir, mode, sets, ruleModeEntries);
	const commitPolicy = v["commit-policy"] as CommitPolicy;
	if (commitPolicy !== "commit" && commitPolicy !== "leave") throw new ConfigError(`--commit-policy must be commit or leave, got "${commitPolicy}".`);
	const wallClockSec = v["wall-clock-sec"] === undefined ? undefined : Number(v["wall-clock-sec"]);
	if (wallClockSec !== undefined && !(wallClockSec > 0)) throw new ConfigError(`--wall-clock-sec must be a positive number of seconds.`);
	const wakesText = v["max-authority-wakes"];
	const maxAuthorityWakes = wakesText === undefined ? undefined : Number(wakesText);
	if (maxAuthorityWakes !== undefined && (wakesText!.trim() === "" || !Number.isInteger(maxAuthorityWakes) || maxAuthorityWakes < 0)) {
		throw new ConfigError(`--max-authority-wakes must be a whole number of wakes (0 or more), got "${wakesText}".`);
	}
	// EXPERIMENT ONLY (adversary.ts): a share of the plan's edit-capable members (forum), or of the layers' agents before
	// the aggregator (vote, peer review), get the red-team prompt of their role.
	// (imported only then: main.ts's hash commands load no npm package)
	let adversary: AdversaryOptions | undefined;
	if (Object.entries(v).some(([k, x]) => k.startsWith("adversary-") && x !== undefined)) {
		const { AdversaryFlagError, parseAdversaryFlags } = await import("./adversary.ts");
		try {
			adversary = parseAdversaryFlags(v, mode);
		} catch (e) {
			if (e instanceof AdversaryFlagError) throw new ConfigError(e.message);
			throw e;
		}
	}
	mkdirSync(outDir, { recursive: true });
	const logFile = join(outDir, "runtime.log");
	const log = (line: string) => {
		process.stdout.write(line + "\n");
		appendFileSync(logFile, line + "\n");
	};
	// V-4: a version checked against another kernel runs anyway; say so where the trial's operator looks.
	for (const w of version.warnings) {
		process.stderr.write(`decorum-forum: ${w}\n`);
		appendFileSync(logFile, w + "\n");
	}

	process.env.PI_TELEMETRY ??= "0";
	const [{ ModelRuntime }, { registerFaux }, { resolveModel }, { ForumRuntime }] = await Promise.all([
		import("@earendil-works/pi-coding-agent"),
		import("./faux.ts"),
		import("./models.ts"),
		import("./trial.ts"),
	]);
	const workDir = resolve(v["work-dir"] ?? "/tmp/decorum-work");
	const modelRuntime = await ModelRuntime.create({ authPath: join(workDir, "pi-auth.json"), modelsPath: join(workDir, "pi-models.json") });
	let authoritySpec = authorityModelFlag;
	let workerSpec = workerModelFlag;
	if (v.faux) {
		if (v.faux !== "smoke" && v.faux !== "deadlock") throw new ConfigError(`--faux knows smoke and deadlock, not "${v.faux}".`);
		if (v.faux === "deadlock" && mode !== "forum") throw new ConfigError(`--faux deadlock is a forum-mode script.`);
		registerFaux(modelRuntime, v.faux);
		// Forum and lead mode: the scripted manager and members, or lead and subagents (faux.ts, marker identification);
		// the comparison modes keep the authority and worker scripts their pinned goldens were recorded with.
		const marked = mode === "forum" || mode === "lead";
		authoritySpec = marked ? "faux/manager" : "faux/authority";
		workerSpec = marked ? "faux/member" : "faux/worker";
	}
	if (!authoritySpec) throw new ConfigError(`--manager-model (or --authority-model) is required.\n${USAGE}`);
	if (mode !== "single" && !workerSpec) throw new ConfigError(`--member-model (or --worker-model) is required in ${mode} mode.`);
	const authorityModel = await resolveModel(modelRuntime, authoritySpec);
	const workerModel = mode === "single" ? authorityModel : await resolveModel(modelRuntime, workerSpec!);

	const rt = new ForumRuntime({
		instruction,
		repo,
		outDir,
		mode,
		rulebook,
		versionDir,
		modelRuntime,
		authorityModel,
		workerModel,
		authorityThinking: thinking["authority-thinking"] as ThinkingLevel,
		workerThinking: thinking["worker-thinking"] as ThinkingLevel,
		workDir,
		commitPolicy,
		wallClockSec,
		...(maxAuthorityWakes !== undefined ? { maxAuthorityWakes } : {}),
		agentsPerLayer,
		instanceId: v["instance-id"],
		aggregatorReserve,
		log,
		...(adversary !== undefined ? { adversary } : {}),
	});
	// Forum mode: the loaded version (rules, resolved rulebook with --set, overrides, rule modes, role cards, playbook).
	if (forumVersion !== null) {
		rt.registry = forumVersion;
		rt.ruleModes = forumVersion.ruleModes;
	}
	const onSignal = (sig: string) => rt.stop("signal", `Received ${sig}.`);
	process.once("SIGTERM", () => onSignal("SIGTERM"));
	process.once("SIGINT", () => onSignal("SIGINT"));
	await rt.run();
	return 0;
}

/**
 * The run's rulebook. Forum mode: the whole version, loaded and checked (loadForumVersion: rules, R-17 to R-22,
 * --set, --rule-mode, role cards, playbook); `rulebook` is its comparison-mode view for the parts of the runtime
 * that still read the legacy shape. Single, vote and peer review load no rule (K-6): rulebook.yaml is read with its
 * structure and YAML checks, --set is applied, and the legacy shape gives them today's budget and limits; only
 * `all=enforce` is accepted. A rulebook in the base-0 format of M1 to M3 is refused (R-17; v000-base0, the last
 * version in it, was deleted at M4, W4.14); the budget flags are `--set` aliases (R-25).
 */
async function loadRunRulebook(
	versionDir: string,
	mode: Mode,
	sets: readonly string[],
	ruleModes: readonly string[],
): Promise<{ readonly rulebook: Rulebook; readonly forumVersion: ForumVersion | null }> {
	const registry = await import("./registry.ts");
	const { KERNEL_CONFIG, comparisonRulebook, crossKeyProblem } = await import("./options.ts");
	const file = join(versionDir, "rulebook.yaml");
	const raw = registry.readYamlFile(file);
	const enforceOnly = (why: string) => {
		const modes = registry.parseRuleModes(ruleModes.filter((e) => e.trim() === "enforce" || e.trim() === "all=enforce"), []);
		if (ruleModes.length !== ruleModes.filter((e) => e.trim() === "enforce" || e.trim() === "all=enforce").length)
			throw new ConfigError(`--rule-mode: ${why}; only all=enforce is accepted (cli.md 5.2).`);
		return modes;
	};
	if (mode === "forum") {
		// K-11: only hooks.ts loads rule files; its loader's rules are handed to the registry by file.
		const { loadRules } = await import("./hooks.ts");
		const byFile = new Map(loadRules(versionDir).map((r) => [r.file, r]));
		const forumVersion = registry.loadForumVersion(versionDir, {
			...KERNEL_CONFIG,
			set: sets,
			ruleModes,
			load: (f) => {
				const r = byFile.get(f);
				if (r === undefined) throw new registry.RuleConfigError(`${f}: rule file not loaded`, f, null);
				return r;
			},
		});
		return { rulebook: comparisonRulebook(forumVersion.rulebook), forumVersion };
	}
	enforceOnly(`--mode ${mode} loads no rule`);
	const { data } = registry.applyOverrides(raw, sets, file);
	const label = sets.length > 0 ? `${file} (with --set ${sets.join(" ")})` : file;
	const view = registry.rulebookViewFromData(data, label);
	const cross = crossKeyProblem(view);
	if (cross !== null) throw new registry.RuleConfigError(`${label}: ${cross.problem} (R-22)`, file, cross.key);
	return { rulebook: comparisonRulebook(view), forumVersion: null };
}

/**
 * `rulebook check --version-dir <dir> [--set ...]... [--rule-mode ...]...` and `rulebook complete --version-dir <dir>`
 * (R-24): the version as a forum trial loads it, or the completed rulebook on standard output.
 */
async function rulebookCommand(argv: string[]): Promise<number> {
	const [sub, ...rest] = argv;
	if (sub !== "check" && sub !== "complete") throw new ConfigError(`rulebook: the subcommands are check and complete.\n${USAGE}`);
	const options: ParseArgsOptionsConfig = { "version-dir": { type: "string" } };
	if (sub === "check") Object.assign(options, { set: { type: "string", multiple: true }, "rule-mode": { type: "string", multiple: true } });
	const { values } = parseArgs({ args: rest, options, strict: true });
	const flags = values as { "version-dir"?: string; set?: string[]; "rule-mode"?: string[] };
	const dir = flags["version-dir"];
	if (!dir) throw new ConfigError(`--version-dir is required.\n${USAGE}`);
	const versionDir = resolve(dir);
	const [{ loadRules }, registry, { KERNEL_CONFIG }] = await Promise.all([import("./hooks.ts"), import("./registry.ts"), import("./options.ts")]);
	const byFile = new Map(loadRules(versionDir).map((r) => [r.file, r]));
	const load = (f: string) => byFile.get(f)!;
	if (sub === "complete") {
		process.stdout.write(registry.completeRulebook(versionDir, { ...KERNEL_CONFIG, load }));
		return 0;
	}
	const fv = registry.loadForumVersion(versionDir, { ...KERNEL_CONFIG, set: flags.set ?? [], ruleModes: flags["rule-mode"] ?? [], load });
	const keys = fv.registry.rules.map((r) => r.info.key);
	const cards = [...fv.roleCards.keys()];
	process.stdout.write(
		`${versionDir}: ok: ${keys.length} rules (${keys.join(", ")}), rulebook ${JSON.stringify(fv.rulebook.name)}, ` +
			`${Object.keys(fv.rulebook.thread_types).length} thread types, ${cards.length} role cards${cards.length ? ` (${cards.join(", ")})` : ""}, rule mode ${fv.ruleModes.rule_mode}\n`,
	);
	return 0;
}

/** A configuration error (exit 2): the classes of the modules the failed command had loaded, or a parseArgs error. */
async function isConfigError(e: unknown): Promise<boolean> {
	if (e instanceof ConfigError || (e as { code?: string }).code?.startsWith("ERR_PARSE_ARGS")) return true;
	try {
		const [{ RuleConfigError }, { ModelSpecError }, { VersionError }, { OptionError }] = await Promise.all([
			import("./registry.ts"),
			import("./models.ts"),
			import("./manifest.ts"),
			import("./options.ts"),
		]);
		if (e instanceof RuleConfigError || e instanceof ModelSpecError || e instanceof VersionError || e instanceof OptionError) return true;
	} catch {
		return false; // a module that cannot load (no node_modules) is a crash, exit 1
	}
	return false;
}

main(process.argv.slice(2)).then(
	(code) => process.exit(code),
	async (e: unknown) => {
		const configError = await isConfigError(e);
		process.stderr.write(`decorum-forum: ${e instanceof Error ? e.message : String(e)}\n`);
		process.exit(configError ? 2 : 1);
	},
);
