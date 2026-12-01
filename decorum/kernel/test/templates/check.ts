// The static contract of the prompt templates (TP-1, TP-3; W2.5) and the checks of the base content (C-4 to C-8),
// moved here from decorum/prompts/check_templates.mjs so decorum/prompts holds only the templates and a README.
// The run-time half (the header parser, the context check, the environment) is src/templates.ts; this file is
// what only a test needs: which variables and fields a template body uses, and whether it keeps to the TP-1
// subset; the reserved policy phrases; the role-card front matter.

import { readFileSync } from "node:fs";
import { nonNull, type TemplateHeader, type TemplateType } from "../../src/templates.ts";

// ---------------------------------------------------------------------------------------------------------------
// Template body: which variables and fields it uses (TP-1 subset only)

const KEYWORDS = new Set(["and", "or", "not", "in", "if", "else", "true", "false", "none", "null", "True", "False", "None"]);
const FILTERS = new Set(["join", "trim", "length", "default"]);
const LOOP_FIELDS = new Set(["index", "index0", "first", "last", "length", "revindex", "revindex0"]);
const TOKEN_RE = /"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\d+(?:\.\d+)?|[A-Za-z_]\w*|==|!=|<=|>=|[|.,()[\]=<>+\-*/%~:]|\s+/g;
const TAG_RE = /\{\{-?([\s\S]*?)-?\}\}|\{%-?([\s\S]*?)-?%\}|\{#([\s\S]*?)#\}/g;

/**
 * Scans the body after the header: every variable used is declared, every declared variable is used, every
 * attribute read is a declared field, and only the TP-1 subset appears (no include, no tests, no other filters).
 */
export function scanTemplate(text: string, header: TemplateHeader): { readonly used: ReadonlySet<string>; readonly errors: readonly string[] } {
	const errors: string[] = [];
	const used = new Set<string>();
	const scopes: Map<string, TemplateType | null>[] = [new Map()];
	const blocks: string[] = [];
	const body = text.slice(header.bodyStart);
	const lineOf = (idx: number) => text.slice(0, header.bodyStart + idx).split("\n").length;
	const lookupLocal = (n: string): { found: boolean; type?: TemplateType | null } => {
		for (let s = scopes.length - 1; s >= 0; s--) if (scopes[s]!.has(n)) return { found: true, type: scopes[s]!.get(n)! };
		return { found: false };
	};
	const inLoop = () => blocks.includes("for");

	const resolve = (chain: string[], line: number): TemplateType | null => {
		const [root, ...attrs] = chain as [string, ...string[]];
		let type: TemplateType | null;
		if (root === "loop") {
			if (!inLoop()) errors.push(`line ${line}: "loop" outside a for loop`);
			if (attrs.length !== 1 || !LOOP_FIELDS.has(attrs[0]!)) errors.push(`line ${line}: unknown loop field "loop.${attrs.join(".")}"`);
			return null;
		}
		const local = lookupLocal(root);
		if (local.found) type = local.type ?? null;
		else if (header.vars.has(root)) {
			used.add(root);
			type = header.vars.get(root)!.type;
		} else {
			errors.push(`line ${line}: variable "${root}" is used but not declared in the header`);
			return null;
		}
		for (const a of attrs) {
			if (type === null) return null;
			const t = nonNull(type)!;
			if (t.kind !== "object") {
				errors.push(`line ${line}: "${chain.join(".")}": "${a}" read from a ${t.kind}`);
				return null;
			}
			if (!t.fields.has(a)) {
				errors.push(`line ${line}: "${chain.join(".")}": field "${a}" is not declared`);
				return null;
			}
			type = t.fields.get(a)!;
		}
		return type;
	};

	const scanExpr = (expr: string, line: number): TemplateType | null => {
		const all = expr.match(TOKEN_RE) ?? [];
		const toks = all.filter((t) => !/^\s+$/.test(t));
		if (all.join("") !== expr) errors.push(`line ${line}: cannot read expression "${expr.trim()}"`);
		let lastType: TemplateType | null = null;
		let chains = 0;
		for (let k = 0; k < toks.length; k++) {
			const t = toks[k]!;
			if (!/^[A-Za-z_]\w*$/.test(t)) continue;
			const prev = toks[k - 1];
			if (prev === ".") continue;
			if (prev === "|") {
				if (!FILTERS.has(t)) errors.push(`line ${line}: filter "${t}" is outside the TP-1 subset (join, trim, length, default)`);
				continue;
			}
			if (t === "is") {
				errors.push(`line ${line}: tests ("is") are outside the TP-1 subset`);
				continue;
			}
			if (KEYWORDS.has(t)) continue;
			const chain = [t];
			while (toks[k + 1] === "." && /^[A-Za-z_]\w*$/.test(toks[k + 2] ?? "")) {
				chain.push(toks[k + 2]!);
				k += 2;
			}
			if (toks[k + 1] === "(" && chain.length > 1) errors.push(`line ${line}: method call "${chain.join(".")}()" is outside the TP-1 subset`);
			lastType = resolve(chain, line);
			chains++;
		}
		const bare = chains === 1 && toks.every((t) => /^[A-Za-z_]\w*$/.test(t) || t === ".");
		return bare ? lastType : null;
	};

	for (const m of body.matchAll(TAG_RE)) {
		const line = lineOf(m.index);
		if (m[3] !== undefined) {
			if (m[3].includes("@var")) errors.push(`line ${line}: "@var" outside the header comment`);
			continue;
		}
		if (m[1] !== undefined) {
			scanExpr(m[1], line);
			continue;
		}
		const stmt = m[2]!.trim();
		const word = stmt.split(/\s+/)[0]!;
		const rest = stmt.slice(word.length);
		switch (word) {
			case "if":
				blocks.push("if");
				scopes.push(new Map());
				scanExpr(rest, line);
				break;
			case "elif":
				if (blocks.at(-1) !== "if") errors.push(`line ${line}: elif without if`);
				scanExpr(rest, line);
				break;
			case "else":
				if (!["if", "for"].includes(blocks.at(-1) ?? "")) errors.push(`line ${line}: else without if or for`);
				break;
			case "endif":
			case "endfor": {
				const open = word.slice(3);
				if (blocks.pop() !== open) errors.push(`line ${line}: ${word} does not close a ${open}`);
				scopes.pop();
				break;
			}
			case "for": {
				const fm = /^\s*([A-Za-z_]\w*)\s*(?:,\s*([A-Za-z_]\w*)\s*)?\s+in\s+([\s\S]+)$/.exec(rest);
				if (!fm) {
					errors.push(`line ${line}: cannot read "{% ${stmt} %}"`);
					break;
				}
				const listType = scanExpr(fm[3]!, line);
				const lt = nonNull(listType);
				const elem = lt && lt.kind === "list" ? lt.of : null;
				if (listType && (!lt || lt.kind !== "list")) errors.push(`line ${line}: "for" over "${fm[3]!.trim()}", which is not declared as a list`);
				blocks.push("for");
				const scope = new Map<string, TemplateType | null>();
				for (const n of [fm[1], fm[2]].filter((x): x is string => Boolean(x))) {
					if (header.vars.has(n)) errors.push(`line ${line}: loop variable "${n}" shadows a declared variable`);
					scope.set(n, fm[2] ? null : elem);
				}
				scopes.push(scope);
				break;
			}
			case "set": {
				const sm = /^\s*([A-Za-z_]\w*)\s*=\s*([\s\S]+)$/.exec(rest);
				if (!sm) {
					errors.push(`line ${line}: only "{% set name = expr %}" is supported`);
					break;
				}
				if (header.vars.has(sm[1]!)) errors.push(`line ${line}: set "${sm[1]}" shadows a declared variable`);
				scopes.at(-1)!.set(sm[1]!, scanExpr(sm[2]!, line));
				break;
			}
			default:
				errors.push(`line ${line}: "{% ${word} %}" is not supported here (allowed: if, elif, else, endif, for, endfor, set)`);
		}
	}
	if (blocks.length) errors.push(`unclosed block(s): ${blocks.join(", ")}`);
	if (/\{\{|\{%|\{#/.test(body.replace(TAG_RE, ""))) errors.push("unbalanced tag delimiters");
	for (const name of header.vars.keys()) if (!used.has(name)) errors.push(`variable "${name}" is declared but never used`);
	return { used, errors };
}

// ---------------------------------------------------------------------------------------------------------------
// Reserved phrases (C-4)

/** test/reserved_phrases.txt: one phrase per line, `#` comments; lower case, whitespace collapsed. */
export function loadReservedPhrases(file: string): string[] {
	return readFileSync(file, "utf8")
		.split("\n")
		.map((l) => l.trim())
		.filter((l) => l && !l.startsWith("#"))
		.map((l) => l.toLowerCase().replace(/\s+/g, " "));
}

/** The reserved phrases a text contains (case-insensitive, whitespace collapsed, inside words too). */
export function findReserved(text: string, phrases: readonly string[]): string[] {
	const norm = text.toLowerCase().replace(/\s+/g, " ");
	return phrases.filter((p) => norm.includes(p));
}

// ---------------------------------------------------------------------------------------------------------------
// Role cards (C-5 to C-8). The loader the kernel runs is registry.ts's (stream A); this is the test's own reading
// of the same front matter, to check the shipped cards.

const CARD_KEYS = ["name", "when_to_use", "tools", "thread_types"];

export interface ParsedCard {
	name?: string;
	when_to_use?: string;
	tools?: string;
	thread_types?: string[];
	body?: string;
}

/** Parses a role card (front matter of four keys, then the persona body). */
export function parseRoleCard(text: string, fileStem: string, threadTypes: readonly string[] | null): { card: ParsedCard | null; errors: string[] } {
	const errors: string[] = [];
	const m = /^---\n([\s\S]*?)\n---\n([\s\S]*)$/.exec(text);
	if (!m) return { card: null, errors: ["no front matter (--- ... ---) at the top"] };
	const card: ParsedCard & Record<string, unknown> = {};
	for (const raw of m[1]!.split("\n")) {
		const line = raw.replace(/\s+#.*$/, "").trimEnd();
		if (!line.trim()) continue;
		const kv = /^([a-z_]+):\s*(.*)$/.exec(line);
		if (!kv) {
			errors.push(`cannot read front matter line: ${raw}`);
			continue;
		}
		const [, k, v] = kv as unknown as [string, string, string];
		if (!CARD_KEYS.includes(k)) errors.push(`unknown key "${k}"`);
		if (k in card) errors.push(`key "${k}" twice`);
		if (k === "thread_types") {
			const lm = /^\[(.*)\]$/.exec(v.trim());
			if (!lm) errors.push("thread_types must be a flow list, e.g. [work] or []");
			card.thread_types = lm ? lm[1]!.split(",").map((s) => s.trim()).filter(Boolean) : [];
		} else card[k] = v.trim();
	}
	for (const k of CARD_KEYS) if (!(k in card)) errors.push(`missing key "${k}"`);
	if (card.name !== undefined && card.name !== fileStem) errors.push(`name "${card.name}" differs from the file name "${fileStem}"`);
	if (card.tools !== undefined && !["inherit", "no_edit"].includes(card.tools)) errors.push(`tools "${card.tools}" is not inherit or no_edit`);
	for (const t of card.thread_types ?? []) if (threadTypes && !threadTypes.includes(t)) errors.push(`unknown thread type "${t}"`);
	card.body = m[2]!.trim();
	if (!card.body) errors.push("empty persona body");
	return { card, errors };
}
