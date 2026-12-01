// Q-M0-4: the prompt corpus. Every case of the matrix is produced by today's prompt functions and must equal
// the saved text byte for byte (M2's Q-M2-1 holds its templates to the same corpus).
// Re-record (only when a prompt change is intended): CORPUS_RECORD=1 node --test test/prompt-corpus.test.ts

import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { test } from "node:test";
import type { Producer } from "./prompt-corpus/corpus.ts";
import { CORPUS_PATH, cases, cells, DIMENSIONS, decodeCorpus, encodeCorpus, EXPECTED_COUNTS, loadCorpus, produce } from "./prompt-corpus/corpus.ts";

const all = cases();
const produced = new Map(all.map((c) => [c.id, produce(c)]));

if (process.env.CORPUS_RECORD === "1") writeFileSync(CORPUS_PATH, encodeCorpus(produced));

test("the corpus matrix has its full size", () => {
	assert.deepEqual(
		Object.values(DIMENSIONS).map((v) => v.length),
		[2, 2, 2, 2, 2, 2, 5, 2, 2],
	);
	assert.equal(cells().length, 1280);
	const counts: Record<string, number> = {};
	for (const c of all) counts[c.fn] = (counts[c.fn] ?? 0) + 1;
	assert.deepEqual(counts, { ...EXPECTED_COUNTS } satisfies Record<Producer, number>);
	assert.deepEqual(EXPECTED_COUNTS, { authoritySystemPrompt: 1281, workerSystemPrompt: 1922, workerFirstPrompt: 2, digest: 4, WORKER_NUDGE: 1, minTeamReprompt: 6 });
	assert.equal(all.length, 3216);
	assert.equal(new Set(all.map((c) => c.id)).size, all.length, "case ids are unique");
});

test("every corpus case reproduces its saved text byte for byte", () => {
	const saved = loadCorpus();
	assert.deepEqual([...saved.keys()], [...produced.keys()], "the saved corpus has exactly the matrix's case ids, in order");
	const differ = [...produced].filter(([id, text]) => saved.get(id) !== text).map(([id]) => id);
	if (differ.length) {
		const id = differ[0]!;
		assert.equal(produced.get(id), saved.get(id), `${differ.length} case(s) differ from the saved corpus; the first is ${id}`);
	}
});

test("the corpus is deterministic and its file round-trips exactly", () => {
	const again = new Map(cases().map((c) => [c.id, produce(c)]));
	assert.deepEqual(again, produced, "a second generation gives the same texts");
	assert.deepEqual(decodeCorpus(encodeCorpus(produced)), produced);
});
