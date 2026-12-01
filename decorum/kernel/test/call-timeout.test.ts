// K-2: a model call that never answers (agents.ts watchModelCalls / modelCallTimedOut). A real trial's manager call
// (kimi-k3, element-web, 2026-12-01) ran 31 minutes until the wall clock stopped the trial, which then ended valid
// with reward 0. Now a call that streams nothing for MODEL_CALL_IDLE_TIMEOUT_SEC, or runs MODEL_CALL_MAX_SEC, is
// aborted, counts as a model call whose retries ran out, and stops the trial: `infra_invalid` / `model_api`.
// Every test runs on a ManualScheduler, so no test waits on a real timer.

import assert from "node:assert/strict";
import { join } from "node:path";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { createAssistantMessageEventStream, createProvider, fauxAssistantMessage, fauxProvider } from "@earendil-works/pi-ai";
import type { AssistantMessage, AssistantMessageEventStream, Model } from "@earendil-works/pi-ai";
import { ModelRuntime } from "@earendil-works/pi-coding-agent";
import { MODEL_CALL_IDLE_TIMEOUT_SEC, MODEL_CALL_MAX_SEC } from "../src/constants.ts";
import { ManualScheduler } from "../src/scheduler.ts";
import type { Schema2Event, Summary2 } from "../src/trace.ts";
import { foldDiffs } from "../src/trace.ts";
import type { ForumRuntime } from "../src/trial.ts";
import { runTrial, tempDir } from "./helpers.ts";
import { comparisonSummaryProblems, eventProblems, summaryProblems } from "./trace-validate.ts";

const events = (outDir: string): Array<Schema2Event & { [field: string]: unknown }> =>
	readFileSync(join(outDir, "forum.jsonl"), "utf8")
		.trim()
		.split("\n")
		.map((l) => JSON.parse(l));

/** pi's wording when a provider SDK throws on the kernel's abort: recorded as `stopReason: "error"`, not "aborted". */
const ABORTED_AS_ERROR = "This operation was aborted";

/** Resolves once the trial's AbortSignal fires (limits.ts stop). */
const abortedBy = (rt: ForumRuntime) =>
	new Promise<void>((resolve) => (rt.abort.signal.aborted ? resolve() : rt.abort.signal.addEventListener("abort", () => resolve(), { once: true })));

/** Lets pi's event chain settle (the stream's events reach the session's listeners a few turns later). */
const settle = async () => {
	for (let i = 0; i < 10; i++) await new Promise((resolve) => setImmediate(resolve));
};

/** The schema 2 checks every K-2 trial must pass: summary and every trace line valid, the fold equal to the summary. */
function assertSchemaAndFold(summary: unknown, outDir: string): void {
	assert.deepEqual(summaryProblems(summary), []);
	const evs = events(outDir);
	for (const e of evs) assert.deepEqual(eventProblems(e), [], JSON.stringify(e));
	assert.deepEqual(foldDiffs(summary as Summary2, evs), []);
}

const ZERO = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };

/**
 * A model runtime whose `manager` model streams its first answer by hand: `control()` gives that call's stream, whose
 * `thinking()` pushes one thinking delta (a `message_update`) and `finish()` answers "Done."; the kernel's abort ends
 * it as aborted. Every later call answers "Done." at once.
 */
async function handStreamed(): Promise<{ rt: ModelRuntime; model: Model<any>; control: () => { thinking(): void; finish(): void } | null; aborted: () => boolean }> {
	const id = "k2-hand";
	const faux = fauxProvider({ provider: id, models: [{ id: "manager", cost: ZERO }] });
	let ctl: { thinking(): void; finish(): void } | null = null;
	let abortedCall = false;
	let n = 0;
	const answer = (model: Model<any>): AssistantMessage => ({ ...fauxAssistantMessage("Done."), api: model.api, provider: model.provider, model: model.id });
	const stream = (model: Model<any>, _ctx: unknown, opts?: { signal?: AbortSignal }): AssistantMessageEventStream => {
		const s = createAssistantMessageEventStream();
		if (n++ > 0) {
			const m = answer(model);
			queueMicrotask(() => {
				s.push({ type: "done", reason: "stop", message: m });
				s.end(m);
			});
			return s;
		}
		const partial: AssistantMessage = { ...answer(model), content: [{ type: "thinking", thinking: "" }] };
		let ended = false;
		queueMicrotask(() => s.push({ type: "start", partial: { ...partial } }));
		opts?.signal?.addEventListener("abort", () => {
			if (ended) return;
			ended = abortedCall = true;
			const m: AssistantMessage = { ...partial, stopReason: "aborted", errorMessage: "Request was aborted" };
			s.push({ type: "error", reason: "aborted", error: m });
			s.end(m);
		});
		ctl = {
			thinking: () => {
				if (ended) return;
				const block = partial.content[0] as { thinking: string };
				block.thinking += "Still thinking. ";
				s.push({ type: "thinking_delta", contentIndex: 0, delta: "Still thinking. ", partial: { ...partial } });
			},
			finish: () => {
				if (ended) return;
				ended = true;
				const m = answer(model);
				s.push({ type: "done", reason: "stop", message: m });
				s.end(m);
			},
		};
		return s;
	};
	const provider = createProvider({ id, auth: { apiKey: { name: "Faux", resolve: async () => ({ auth: {} }) } }, models: faux.models, api: { stream, streamSimple: stream } } as never);
	const rt = await ModelRuntime.create({ authPath: join(tempDir(), "auth.json"), modelsPath: join(tempDir(), "models.json") });
	rt.registerNativeProvider(provider as never);
	return { rt, model: rt.getModel(id, "manager")!, control: () => ctl, aborted: () => abortedCall };
}

test("K-2: a model call that never answers is aborted after MODEL_CALL_IDLE_TIMEOUT_SEC; the trial stops at once, infra_invalid / model_api", async () => {
	const scheduler = new ManualScheduler();
	let runtime!: ForumRuntime;
	let asked = false;
	const run = runTrial(
		{
			// the provider accepts the call and never answers; the SDK throws on the kernel's abort
			manager: async () => {
				asked = true;
				await abortedBy(runtime);
				throw new Error(ABORTED_AS_ERROR);
			},
		},
		{ set: { "forum.team.min": 0, "limits.wall_clock_sec": 2880 }, extra: { scheduler }, onRuntime: (r) => (runtime = r) },
	);
	while (!asked) await new Promise((resolve) => setImmediate(resolve));
	const t0 = scheduler.now();
	await scheduler.advance((MODEL_CALL_IDLE_TIMEOUT_SEC - 1) * 1000);
	assert.equal(runtime.stopped, null, "nothing happens before the idle timeout");
	await scheduler.advance(1000);
	const { summary, outDir } = await run;
	const s = summary as unknown as Summary2;
	assert.equal(scheduler.now() - t0, MODEL_CALL_IDLE_TIMEOUT_SEC * 1000, "the trial ended at the timeout, not at the wall clock");
	assert.equal(runtime.stopped, "model_call_timeout");
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["error", false, "infra_invalid", "model_api"]);
	assert.deepEqual(s.model_call_retries, { total: 0, exhausted: 1 }, "counted once, though pi records the aborted call as an error");
	const manager = runtime.agents.get("manager")!;
	assert.ok(manager.errors.includes(ABORTED_AS_ERROR), "pi recorded the aborted call as an error");
	assert.ok(manager.errors.some((e) => e.includes(`has streamed nothing for ${MODEL_CALL_IDLE_TIMEOUT_SEC} s`)), manager.errors.join(" | "));
	const evs = events(outDir);
	assert.deepEqual(evs.filter((e) => e.kind === "limit_stop"), [], "not a limit");
	assert.equal(evs.filter((e) => e.kind === "note" && String(e.text).startsWith("stopping: model_call_timeout: manager's model call")).length, 1);
	assertSchemaAndFold(summary, outDir);
});

test("K-2: a model call that keeps streaming (thinking deltas) past MODEL_CALL_IDLE_TIMEOUT_SEC is not aborted", async () => {
	const scheduler = new ManualScheduler();
	const hand = await handStreamed();
	let runtime!: ForumRuntime;
	const run = runTrial({}, { set: { "forum.team.min": 0, "limits.wall_clock_sec": 2880 }, extra: { scheduler, modelRuntime: hand.rt, managerModel: hand.model } as never, onRuntime: (r) => (runtime = r) });
	while (hand.control() === null) await new Promise((resolve) => setImmediate(resolve));
	await settle();
	// a thinking delta every 250 s for 750 s: idle never reaches the limit, the call runs longer than it
	const step = 250;
	assert.ok(step < MODEL_CALL_IDLE_TIMEOUT_SEC && 3 * step > MODEL_CALL_IDLE_TIMEOUT_SEC && 3 * step < MODEL_CALL_MAX_SEC);
	for (let i = 0; i < 3; i++) {
		await scheduler.advance(step * 1000);
		hand.control()!.thinking();
		await settle();
	}
	assert.equal(runtime.stopped, null);
	hand.control()!.finish();
	const { summary, outDir } = await run;
	const s = summary as unknown as Summary2;
	assert.equal(hand.aborted(), false, "the streaming call was not aborted");
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["manager_done", true, "valid", null]);
	assert.deepEqual(s.model_call_retries, { total: 0, exhausted: 0 });
	assertSchemaAndFold(summary, outDir);
});

test("K-2: a model call that streams without end (a runaway generation) is aborted at MODEL_CALL_MAX_SEC: infra_invalid / model_api", async () => {
	const scheduler = new ManualScheduler();
	const hand = await handStreamed();
	let runtime!: ForumRuntime;
	const run = runTrial({}, { set: { "forum.team.min": 0, "limits.wall_clock_sec": 2880 }, extra: { scheduler, modelRuntime: hand.rt, managerModel: hand.model } as never, onRuntime: (r) => (runtime = r) });
	while (hand.control() === null) await new Promise((resolve) => setImmediate(resolve));
	await settle();
	const t0 = scheduler.now();
	while (!runtime.stopped && scheduler.now() - t0 < 2000_000) {
		await scheduler.advance(100_000);
		hand.control()!.thinking();
		await settle();
	}
	const { summary, outDir } = await run;
	const s = summary as unknown as Summary2;
	assert.equal(hand.aborted(), true, "the kernel aborted the call");
	assert.equal(scheduler.now() - t0, MODEL_CALL_MAX_SEC * 1000, "stopped at the per-call limit, not at the wall clock");
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["error", false, "infra_invalid", "model_api"]);
	assert.deepEqual(s.model_call_retries, { total: 0, exhausted: 1 });
	assert.ok(runtime.agents.get("manager")!.errors.some((e) => e.includes(`has run ${MODEL_CALL_MAX_SEC} s without finishing`)));
	assertSchemaAndFold(summary, outDir);
});

test("K-2 in the comparison modes: the single agent's call that never answers stops the trial, infra_invalid / model_api", async () => {
	const scheduler = new ManualScheduler();
	let runtime!: ForumRuntime;
	let asked = false;
	const run = runTrial(
		{
			"*": async () => {
				asked = true;
				await abortedBy(runtime);
				throw new Error(ABORTED_AS_ERROR);
			},
		},
		{ mode: "single", extra: { scheduler }, onRuntime: (r) => (runtime = r) },
	);
	while (!asked) await new Promise((resolve) => setImmediate(resolve));
	await scheduler.advance(MODEL_CALL_IDLE_TIMEOUT_SEC * 1000);
	const { summary } = await run;
	const s = summary as unknown as { end_reason: string; valid: boolean; validity: string; infra_reason: string | null; model_call_retries?: unknown };
	assert.deepEqual([s.end_reason, s.valid, s.validity, s.infra_reason], ["model_call_timeout", false, "infra_invalid", "model_api"]);
	assert.equal(runtime.stats.model_call_retries.exhausted, 1);
	assert.deepEqual(comparisonSummaryProblems(summary), []);
});
