// Validators for the frozen trace schema 2 (test/trace.schema.json, MC WC.1), for any test that checks what the
// kernel writes (Q-M4-20: every event of every scripted trial; summaries; TR-7 comparison summaries). Not a test file.

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

export const TRACE_SCHEMA_PATH = join(import.meta.dirname, "trace.schema.json");
export const TRACE_SCHEMA = JSON.parse(readFileSync(TRACE_SCHEMA_PATH, "utf8")) as { $id: string; $defs: Record<string, Record<string, unknown>> };

interface AjvError { instancePath: string; message?: string; keyword: string; params: unknown }
interface Validate { (data: unknown): boolean; errors?: AjvError[] | null }
interface AjvLike { addSchema(s: object): AjvLike; getSchema(ref: string): Validate | undefined }

const require = createRequire(import.meta.url);
const Ajv2020 = require("ajv/dist/2020.js") as { default: new (opts: object) => AjvLike };
const ajv = new Ajv2020.default({ strict: false, allErrors: true }).addSchema(TRACE_SCHEMA);

function validator(def: string): (data: unknown) => string[] {
	const v = ajv.getSchema(`${TRACE_SCHEMA.$id}#/$defs/${def}`);
	if (!v) throw new Error(`trace.schema.json has no $defs.${def}`);
	return (data) => (v(data) ? [] : (v.errors ?? []).map((e) => `${e.instancePath || "(root)"} ${e.keyword}: ${e.message ?? ""} ${JSON.stringify(e.params)}`));
}

/** Problems of one forum.jsonl line against `$defs/event`; empty when valid. */
export const eventProblems = validator("event");
/** Problems of a forum-mode summary.json against `$defs/summary`. */
export const summaryProblems = validator("summary");
/** Problems of a comparison-mode summary.json's TR-7 fields against `$defs/comparison_summary_validity`. */
export const comparisonSummaryProblems = validator("comparison_summary_validity");

/** Every `kind` the schema's event union admits (from each `ev_*` definition's `kind` const or enum). */
export function schemaEventKinds(): string[] {
	const kinds: string[] = [];
	for (const [name, def] of Object.entries(TRACE_SCHEMA.$defs)) {
		if (!name.startsWith("ev_")) continue;
		const k = (def.properties as { kind?: { const?: string; enum?: string[] } } | undefined)?.kind;
		if (k?.const) kinds.push(k.const);
		for (const e of k?.enum ?? []) kinds.push(e);
	}
	return kinds.sort();
}

// ---------------------------------------------------------------------------------------------------------
// A forum runtime with a schema 2 trace, for unit tests of trace.ts (stream D) before forum mode switches over
// ---------------------------------------------------------------------------------------------------------

import { loadRules } from "../src/hooks.ts";
import type { ForumVersion, RuleModes } from "../src/registry.ts";
import { buildRegistry, ENFORCE_ALL, readRulebookView } from "../src/registry.ts";
import { BASE_RULEBOOK } from "../src/rulebook.ts";
import { trialStartedEvent } from "../src/trace.ts";
import { ForumRuntime } from "../src/trial.ts";
import { gitRepo, scriptedRuntime, tempDir } from "./helpers.ts";

/** decorum/versions/v000-base: the base-1 version (19 rules). */
export const V_BASE_DIR = join(import.meta.dirname, "..", "..", "versions", "v000-base");

/** v000-base loaded the way stream A's loadForumVersion will return it (no --set unless given). */
export function baseVersion(opts: { overrides?: Record<string, unknown>; ruleModes?: RuleModes } = {}): ForumVersion {
	return {
		dir: V_BASE_DIR,
		registry: buildRegistry(loadRules(V_BASE_DIR)),
		rulebook: readRulebookView(join(V_BASE_DIR, "rulebook.yaml")),
		overrides: (opts.overrides ?? {}) as ForumVersion["overrides"],
		ruleModes: opts.ruleModes ?? ENFORCE_ALL,
		roleCards: new Map(),
		playbook: { manager: "", member: "" },
	};
}

/**
 * A forum-mode ForumRuntime on v000-base that has not run: `registry` set, and (unless `start: false`) the trace
 * started with `trial_started`, so trace.ts treats it as schema 2. The clock is fixed unless `now` is given.
 */
export async function v2Runtime(opts: { start?: boolean; ruleModes?: RuleModes; overrides?: Record<string, unknown>; now?: () => number } = {}): Promise<ForumRuntime> {
	const { rt: modelRuntime, authority, worker } = await scriptedRuntime({});
	const rt = new ForumRuntime({
		instruction: "Do the task.",
		repo: gitRepo(),
		outDir: tempDir("decorum-out-"),
		mode: "forum",
		rulebook: BASE_RULEBOOK,
		versionDir: V_BASE_DIR,
		modelRuntime,
		authorityModel: authority,
		workerModel: worker,
		authorityThinking: "off",
		workerThinking: "off",
		workDir: tempDir("decorum-work-"),
		log: () => undefined,
		now: opts.now ?? (() => Date.parse("2026-12-01T10:00:00.000Z")),
	});
	rt.registry = baseVersion({ overrides: opts.overrides, ruleModes: opts.ruleModes });
	rt.ruleModes = rt.registry.ruleModes;
	if (opts.start !== false) rt.trace.emit(trialStartedEvent(rt));
	return rt;
}
