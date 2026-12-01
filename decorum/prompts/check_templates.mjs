#!/usr/bin/env node
// Static contract check of the prompt templates (TP-3, W2.5) and the base content (C-4, C-5, C-6).
//
//   node decorum/prompts/check_templates.mjs [--out <dir>]
//
// 1. Every *.md.j2 here begins with a variable header (README.md, "Variable header"). Every variable the
//    template uses is declared, every declared variable is used, and every attribute it reads (task.id,
//    loop variable fields) is a declared field. Only the TP-1 subset of Nunjucks is accepted.
// 2. The manager and member templates end with the TP-10 marker line.
// 3. No fixed template, playbook file or role card contains a reserved policy phrase
//    (decorum/kernel/test/reserved_phrases.txt, C-4).
// 4. The four base role cards parse (C-5, C-6, C-8).
// 5. Each template's fixture context (decorum/kernel/test/fixtures/templates/<name>.json) has exactly the
//    declared keys, with values of the declared types.
// 6. If Nunjucks can be found (NUNJUCKS_DIR, decorum/kernel/node_modules, base_forum/runtime/node_modules),
//    every template is rendered with the TP-2 environment, and dropping any one variable must throw and name it.
//    With --out, the rendered fixtures are written there for review.
//
// Exit 0 when everything passes, 1 otherwise. Node built-ins only; the functions are exported so the kernel's
// TP-3 test can reuse them.

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

// ---------------------------------------------------------------------------------------------------------------
// Header

export const MARKER_RE = /^<!-- decorum-agent: (\S+) role: (manager|member) -->$/;
const VAR_RE = /^@var\s+([a-z_][a-z0-9_]*)\s*:\s*(.+?)\s+--\s+(\S.*)$/;

/** Parses the variable header: the comment that opens the file. Returns { vars: Map(name -> {type, typeText, meaning}), bodyStart, errors }. */
export function parseHeader(text) {
	const errors = [];
	const vars = new Map();
	if (!text.startsWith("{#")) return { vars, bodyStart: 0, errors: ["the file does not begin with the variable header comment ({#)"] };
	const end = text.indexOf("#}");
	if (end < 0) return { vars, bodyStart: 0, errors: ["the variable header comment is not closed"] };
	if (text[end - 1] !== "-") errors.push('the variable header must close with "-#}" so the newline after it is not rendered');
	const inner = text.slice(2, end - 1);
	let sawName = false;
	for (const raw of inner.split("\n")) {
		const line = raw.trim();
		if (line.startsWith("decorum-template:")) sawName = true;
		if (!line.startsWith("@var")) continue;
		const m = VAR_RE.exec(line);
		if (!m) {
			errors.push(`malformed declaration: ${line}`);
			continue;
		}
		const [, name, typeText, meaning] = m;
		if (vars.has(name)) errors.push(`variable "${name}" is declared twice`);
		let type;
		try {
			type = parseType(typeText);
		} catch (e) {
			errors.push(`variable "${name}": ${e.message}`);
			continue;
		}
		vars.set(name, { type, typeText, meaning });
	}
	if (!sawName) errors.push('the header has no "decorum-template: <file>" line');
	return { vars, bodyStart: end + 2, errors };
}

/** Type grammar: union := alt ("|" alt)*; alt := string | int | bool | null | list[union] | { name: union, ... }. */
export function parseType(src) {
	let i = 0;
	const ws = () => {
		while (i < src.length && /\s/.test(src[i])) i++;
	};
	const expect = (s) => {
		ws();
		if (!src.startsWith(s, i)) throw new Error(`type "${src}": expected "${s}" at ${i}`);
		i += s.length;
	};
	const ident = () => {
		ws();
		const m = /^[a-z_][a-z0-9_]*/.exec(src.slice(i));
		if (!m) throw new Error(`type "${src}": expected a name at ${i}`);
		i += m[0].length;
		return m[0];
	};
	const union = () => {
		const alts = [alt()];
		for (ws(); src[i] === "|"; ws()) {
			i++;
			alts.push(alt());
		}
		return alts.length === 1 ? alts[0] : { kind: "union", alts };
	};
	const alt = () => {
		ws();
		if (src[i] === "{") {
			i++;
			const fields = new Map();
			for (;;) {
				const f = ident();
				expect(":");
				if (fields.has(f)) throw new Error(`type "${src}": field "${f}" twice`);
				fields.set(f, union());
				ws();
				if (src[i] === ",") {
					i++;
					continue;
				}
				expect("}");
				return { kind: "object", fields };
			}
		}
		const name = ident();
		if (name === "list") {
			expect("[");
			const of = union();
			expect("]");
			return { kind: "list", of };
		}
		if (["string", "int", "bool", "null"].includes(name)) return { kind: name };
		throw new Error(`type "${src}": unknown type "${name}"`);
	};
	const t = union();
	ws();
	if (i !== src.length) throw new Error(`type "${src}": unexpected text at ${i}`);
	return t;
}

const nonNull = (t) => {
	if (t?.kind !== "union") return t;
	const rest = t.alts.filter((a) => a.kind !== "null");
	return rest.length === 1 ? rest[0] : { kind: "union", alts: rest };
};

/** Checks a context value against a declared type; returns a list of problems. */
export function checkValue(type, value, where) {
	switch (type.kind) {
		case "string":
			return typeof value === "string" ? [] : [`${where}: expected a string`];
		case "int":
			return Number.isInteger(value) ? [] : [`${where}: expected an integer`];
		case "bool":
			return typeof value === "boolean" ? [] : [`${where}: expected a boolean`];
		case "null":
			return value === null ? [] : [`${where}: expected null`];
		case "list":
			if (!Array.isArray(value)) return [`${where}: expected a list`];
			return value.flatMap((v, k) => checkValue(type.of, v, `${where}[${k}]`));
		case "object": {
			if (value === null || typeof value !== "object" || Array.isArray(value)) return [`${where}: expected an object`];
			const out = [];
			for (const [f, ft] of type.fields) {
				if (!(f in value)) out.push(`${where}.${f}: missing`);
				else out.push(...checkValue(ft, value[f], `${where}.${f}`));
			}
			for (const f of Object.keys(value)) if (!type.fields.has(f)) out.push(`${where}.${f}: not declared`);
			return out;
		}
		case "union": {
			for (const a of type.alts) if (checkValue(a, value, where).length === 0) return [];
			return [`${where}: matches none of the declared alternatives`];
		}
	}
	return [`${where}: unknown type`];
}

// ---------------------------------------------------------------------------------------------------------------
// Template body: which variables and fields it uses (TP-1 subset only)

const KEYWORDS = new Set(["and", "or", "not", "in", "if", "else", "true", "false", "none", "null", "True", "False", "None"]);
const FILTERS = new Set(["join", "trim", "length", "default"]);
const LOOP_FIELDS = new Set(["index", "index0", "first", "last", "length", "revindex", "revindex0"]);
const TOKEN_RE = /"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\d+(?:\.\d+)?|[A-Za-z_]\w*|==|!=|<=|>=|[|.,()[\]=<>+\-*/%~:]|\s+/g;

/** Scans the body after the header. Returns { used: Set of root names, errors }. */
export function scanTemplate(text, header) {
	const errors = [];
	const used = new Set();
	const scopes = [new Map()]; // local name -> element type (or null if unknown)
	const blocks = [];
	const body = text.slice(header.bodyStart);
	const lineOf = (idx) => text.slice(0, header.bodyStart + idx).split("\n").length;
	const lookupLocal = (n) => {
		for (let s = scopes.length - 1; s >= 0; s--) if (scopes[s].has(n)) return { found: true, type: scopes[s].get(n) };
		return { found: false };
	};
	const inLoop = () => blocks.includes("for");

	// Resolves a chain root.a.b; records use; returns its type (or null when unknown).
	const resolve = (chain, line) => {
		const [root, ...attrs] = chain;
		let type;
		if (root === "loop") {
			if (!inLoop()) errors.push(`line ${line}: "loop" outside a for loop`);
			if (attrs.length !== 1 || !LOOP_FIELDS.has(attrs[0])) errors.push(`line ${line}: unknown loop field "loop.${attrs.join(".")}"`);
			return null;
		}
		const local = lookupLocal(root);
		if (local.found) type = local.type;
		else if (header.vars.has(root)) {
			used.add(root);
			type = header.vars.get(root).type;
		} else {
			errors.push(`line ${line}: variable "${root}" is used but not declared in the header`);
			return null;
		}
		for (const a of attrs) {
			if (type == null) return null;
			const t = nonNull(type);
			if (t.kind !== "object") {
				errors.push(`line ${line}: "${chain.join(".")}": "${a}" read from a ${t.kind}`);
				return null;
			}
			if (!t.fields.has(a)) {
				errors.push(`line ${line}: "${chain.join(".")}": field "${a}" is not declared`);
				return null;
			}
			type = t.fields.get(a);
		}
		return type;
	};

	// Scans an expression; returns the type of the expression when it is a bare chain, else null.
	const scanExpr = (expr, line) => {
		const all = expr.match(TOKEN_RE) ?? [];
		const toks = all.filter((t) => !/^\s+$/.test(t));
		if (all.join("") !== expr) errors.push(`line ${line}: cannot read expression "${expr.trim()}"`);
		let lastType = null;
		let chains = 0;
		for (let k = 0; k < toks.length; k++) {
			const t = toks[k];
			if (!/^[A-Za-z_]\w*$/.test(t)) continue;
			const prev = toks[k - 1];
			if (prev === ".") continue; // attribute, handled with its root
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
				chain.push(toks[k + 2]);
				k += 2;
			}
			if (toks[k + 1] === "(" && chain.length > 1) errors.push(`line ${line}: method call "${chain.join(".")}()" is outside the TP-1 subset`);
			lastType = resolve(chain, line);
			chains++;
		}
		const bare = chains === 1 && toks.every((t) => /^[A-Za-z_]\w*$/.test(t) || t === ".");
		return bare ? lastType : null;
	};

	const TAG_RE = /\{\{-?([\s\S]*?)-?\}\}|\{%-?([\s\S]*?)-?%\}|\{#([\s\S]*?)#\}/g;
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
		const stmt = m[2].trim();
		const word = stmt.split(/\s+/)[0];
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
				if (!["if", "for"].includes(blocks.at(-1))) errors.push(`line ${line}: else without if or for`);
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
				const listType = scanExpr(fm[3], line);
				const lt = nonNull(listType);
				const elem = lt && lt.kind === "list" ? lt.of : null;
				if (listType && (!lt || lt.kind !== "list")) errors.push(`line ${line}: "for" over "${fm[3].trim()}", which is not declared as a list`);
				blocks.push("for");
				const scope = new Map();
				for (const n of [fm[1], fm[2]].filter(Boolean)) {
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
				if (header.vars.has(sm[1])) errors.push(`line ${line}: set "${sm[1]}" shadows a declared variable`);
				scopes.at(-1).set(sm[1], scanExpr(sm[2], line));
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

/** What the kernel's render function must do before rendering: the context has exactly the declared keys. Throws naming the key. */
export function assertContext(templateName, header, ctx) {
	for (const name of header.vars.keys()) if (!(name in ctx)) throw new Error(`${templateName}: missing variable "${name}"`);
	for (const key of Object.keys(ctx)) if (!header.vars.has(key)) throw new Error(`${templateName}: variable "${key}" is not declared in the template's header`);
}

// ---------------------------------------------------------------------------------------------------------------
// Reserved phrases (C-4) and role cards (C-5..C-8)

export function loadReservedPhrases(file) {
	return fs
		.readFileSync(file, "utf8")
		.split("\n")
		.map((l) => l.trim())
		.filter((l) => l && !l.startsWith("#"))
		.map((l) => l.toLowerCase().replace(/\s+/g, " "));
}

export function findReserved(text, phrases) {
	const norm = text.toLowerCase().replace(/\s+/g, " ");
	return phrases.filter((p) => norm.includes(p));
}

const CARD_KEYS = ["name", "when_to_use", "tools", "thread_types"];

/** Parses a role card (front matter of four keys, then the persona body). Returns { card, errors }. */
export function parseRoleCard(text, fileStem, threadTypes) {
	const errors = [];
	const m = /^---\n([\s\S]*?)\n---\n([\s\S]*)$/.exec(text);
	if (!m) return { card: null, errors: ["no front matter (--- ... ---) at the top"] };
	const card = {};
	for (const raw of m[1].split("\n")) {
		const line = raw.replace(/\s+#.*$/, "").trimEnd();
		if (!line.trim()) continue;
		const kv = /^([a-z_]+):\s*(.*)$/.exec(line);
		if (!kv) {
			errors.push(`cannot read front matter line: ${raw}`);
			continue;
		}
		const [, k, v] = kv;
		if (!CARD_KEYS.includes(k)) errors.push(`unknown key "${k}"`);
		if (k in card) errors.push(`key "${k}" twice`);
		if (k === "thread_types") {
			const lm = /^\[(.*)\]$/.exec(v.trim());
			if (!lm) errors.push("thread_types must be a flow list, e.g. [work]");
			card[k] = lm ? lm[1].split(",").map((s) => s.trim()).filter(Boolean) : [];
		} else card[k] = v.trim();
	}
	for (const k of CARD_KEYS) if (!(k in card)) errors.push(`missing key "${k}"`);
	if (card.name !== undefined && card.name !== fileStem) errors.push(`name "${card.name}" differs from the file name "${fileStem}"`);
	if (card.tools !== undefined && !["inherit", "no_edit"].includes(card.tools)) errors.push(`tools "${card.tools}" is not inherit or no_edit`);
	for (const t of card.thread_types ?? []) if (threadTypes && !threadTypes.includes(t)) errors.push(`unknown thread type "${t}"`);
	card.body = m[2].trim();
	if (!card.body) errors.push("empty persona body");
	return { card, errors };
}

/** Thread type names of a rulebook.yaml, without a YAML library: the two-space keys under thread_types. */
export function rulebookThreadTypes(yamlText) {
	const lines = yamlText.split("\n");
	const start = lines.findIndex((l) => /^thread_types:\s*(#.*)?$/.test(l));
	if (start < 0) return null;
	const out = [];
	for (const l of lines.slice(start + 1)) {
		if (/^\S/.test(l)) break;
		const m = /^ {2}([a-z][a-z0-9_-]*):\s*(#.*)?$/.exec(l);
		if (m) out.push(m[1]);
	}
	return out;
}

// ---------------------------------------------------------------------------------------------------------------
// Nunjucks (optional)

function findNunjucks(repo) {
	const dirs = [process.env.NUNJUCKS_DIR, path.join(repo, "decorum/kernel/node_modules"), path.join(repo, "base_forum/runtime/node_modules")].filter(Boolean);
	for (const d of dirs) {
		try {
			const req = createRequire(path.join(d, "noop.js"));
			return { nunjucks: req("nunjucks"), from: d };
		} catch {}
	}
	return null;
}

/** The TP-2 environment. */
export function makeEnv(nunjucks, promptsDir) {
	return new nunjucks.Environment(new nunjucks.FileSystemLoader(promptsDir), { autoescape: false, throwOnUndefined: true, trimBlocks: true, lstripBlocks: true });
}

/** Reference render: check the context, render, strip trailing whitespace (templates end with a newline as files do). */
export function renderChecked(env, file, header, ctx) {
	assertContext(file, header, ctx);
	return env.render(file, ctx).trimEnd();
}

// ---------------------------------------------------------------------------------------------------------------
// Main

function main() {
	const here = path.dirname(fileURLToPath(import.meta.url));
	const decorum = path.resolve(here, "..");
	const repo = path.resolve(decorum, "..");
	const outIdx = process.argv.indexOf("--out");
	const outDir = outIdx > 0 ? path.resolve(process.argv[outIdx + 1]) : null;
	const fixturesDir = path.join(decorum, "kernel/test/fixtures/templates");
	const reservedFile = path.join(decorum, "kernel/test/reserved_phrases.txt");
	const versionDir = path.join(decorum, "versions/v000-base");
	const problems = [];
	const report = (where, list) => list.forEach((p) => problems.push(`${where}: ${p}`));

	const phrases = loadReservedPhrases(reservedFile);
	const files = fs.readdirSync(here).filter((f) => f.endsWith(".md.j2")).sort();
	const expected = ["brief", "digest", "manager", "manager_sent_back", "member", "nudge", "reference_guide", "refusal"].map((s) => `${s}.md.j2`);
	for (const f of expected) if (!files.includes(f)) problems.push(`prompts: ${f} is missing (04 section 2.2)`);

	const headers = new Map();
	for (const f of files) {
		const text = fs.readFileSync(path.join(here, f), "utf8");
		const header = parseHeader(text);
		report(f, header.errors);
		if (!text.slice(0, header.bodyStart).includes(`decorum-template: ${f}`)) problems.push(`${f}: the header's decorum-template line does not name this file`);
		headers.set(f, header);
		report(f, scanTemplate(text, header).errors);
		report(f, findReserved(text, phrases).map((p) => `reserved policy phrase "${p}" (C-4)`));
		if (f === "manager.md.j2" || f === "member.md.j2") {
			const last = text.trimEnd().split("\n").at(-1);
			const want = f === "manager.md.j2" ? "<!-- decorum-agent: manager role: manager -->" : "<!-- decorum-agent: {{ name }} role: member -->";
			if (last !== want) problems.push(`${f}: the last line must be the TP-10 marker ${want}`);
		}
		if (f === "reference_guide.md.j2")
			for (const name of header.vars.keys()) if (/mode/.test(name)) problems.push(`${f}: "${name}": the guide must not depend on the rule mode (Q-M4-6)`);
	}

	// Playbook and role cards.
	const playbookFiles = [];
	const walk = (d) => {
		if (!fs.existsSync(d)) return;
		for (const e of fs.readdirSync(d, { withFileTypes: true })) {
			const p = path.join(d, e.name);
			if (e.isDirectory()) walk(p);
			else playbookFiles.push(p);
		}
	};
	walk(path.join(versionDir, "playbook"));
	for (const f of ["manager.md", "member.md"]) if (!fs.existsSync(path.join(versionDir, "playbook", f))) problems.push(`playbook/${f} is missing (V-5)`);
	for (const p of playbookFiles) report(path.relative(decorum, p), findReserved(fs.readFileSync(p, "utf8"), phrases).map((x) => `reserved policy phrase "${x}" (C-4)`));
	const rulebookPath = [path.join(versionDir, "rulebook.yaml"), path.join(decorum, "evolver/contracts/fixtures/v000-base/rulebook.yaml")].find((p) => fs.existsSync(p));
	const threadTypes = rulebookPath ? rulebookThreadTypes(fs.readFileSync(rulebookPath, "utf8")) : null;
	const wantCards = { implementer: "inherit", tester: "inherit", reviewer: "no_edit", investigator: "no_edit" };
	const teamDir = path.join(versionDir, "team");
	const cards = fs.existsSync(teamDir) ? fs.readdirSync(teamDir).filter((f) => f.endsWith(".md")) : [];
	for (const [name, tools] of Object.entries(wantCards)) {
		const f = `${name}.md`;
		if (!cards.includes(f)) {
			problems.push(`team/${f} is missing (C-6)`);
			continue;
		}
		const text = fs.readFileSync(path.join(teamDir, f), "utf8");
		const { card, errors } = parseRoleCard(text, name, threadTypes);
		report(`team/${f}`, errors);
		if (card && card.tools !== tools) problems.push(`team/${f}: tools must be ${tools} (C-6)`);
		report(`team/${f}`, findReserved(text, phrases).map((x) => `reserved policy phrase "${x}"`));
	}
	for (const f of cards) if (!(f.slice(0, -3) in wantCards)) problems.push(`team/${f}: not one of the four base cards (C-6)`);

	// Fixture contexts.
	const contexts = new Map();
	for (const f of files) {
		const fx = path.join(fixturesDir, f.replace(/\.md\.j2$/, ".json"));
		if (!fs.existsSync(fx)) {
			problems.push(`${f}: no fixture context ${path.relative(decorum, fx)}`);
			continue;
		}
		const ctx = JSON.parse(fs.readFileSync(fx, "utf8"));
		contexts.set(f, ctx);
		const header = headers.get(f);
		try {
			assertContext(f, header, ctx);
		} catch (e) {
			problems.push(`fixture ${path.basename(fx)}: ${e.message}`);
		}
		for (const [name, v] of header.vars) if (name in ctx) report(`fixture ${path.basename(fx)}`, checkValue(v.type, ctx[name], name));
	}

	// Optional rendering.
	const nj = findNunjucks(repo);
	let rendered = 0;
	if (!nj) console.log("nunjucks not found (set NUNJUCKS_DIR to a node_modules folder that has it): rendering skipped, static checks only");
	else {
		const env = makeEnv(nj.nunjucks, here);
		const outputs = new Map();
		for (const [f, ctx] of contexts) {
			try {
				outputs.set(f, renderChecked(env, f, headers.get(f), ctx));
				rendered++;
			} catch (e) {
				problems.push(`${f}: render failed: ${e.message}`);
				continue;
			}
			for (const name of headers.get(f).vars.keys()) {
				const partial = { ...ctx };
				delete partial[name];
				try {
					renderChecked(env, f, headers.get(f), partial);
					problems.push(`${f}: rendering without "${name}" did not throw`);
				} catch (e) {
					if (!e.message.includes(`"${name}"`)) problems.push(`${f}: rendering without "${name}" threw without naming it: ${e.message}`);
				}
			}
		}
		// The prompts as an agent sees them: the rendered guide inside the manager and member prompts.
		const guide = outputs.get("reference_guide.md.j2");
		for (const f of ["manager.md.j2", "member.md.j2"]) {
			if (!guide || !contexts.has(f)) continue;
			const pb = path.join(versionDir, "playbook", f.replace(".md.j2", ".md"));
			const playbook = fs.existsSync(pb) ? fs.readFileSync(pb, "utf8").trimEnd() : contexts.get(f).playbook;
			const out = renderChecked(env, f, headers.get(f), { ...contexts.get(f), playbook, reference_guide: guide });
			outputs.set(f.replace(".md.j2", ".full.md.j2"), out);
			const marker = MARKER_RE.exec(out.split("\n").at(-1));
			if (!marker) problems.push(`${f}: rendered prompt does not end with the TP-10 marker`);
			else if (f === "member.md.j2" && marker[1] !== contexts.get(f).name) problems.push(`${f}: marker names "${marker[1]}"`);
			if (/\n{3,}/.test(out)) problems.push(`${f}: rendered prompt has runs of blank lines`);
		}
		// The other branches of each template, so their whitespace is checked too.
		const variants = [
			["member.md.j2", { persona: null, role_card: null, branch: "decorum/m3", cwd: "/work/worktrees/m3", playbook: "" }],
			["member.md.j2", { commit_policy: "leave" }],
			["manager.md.j2", { commit_policy: "leave", playbook: "", role_cards: [] }],
			["reference_guide.md.j2", (c) => ({ forum_rules: c.forum_rules.map((r) => ({ ...r, sentence: null })), norms: "Be brief.", limits_of_enforcement: [] })],
			["digest.md.j2", (c) => ({ lines: c.lines.slice(0, 1), status: null })],
			["brief.md.j2", (c) => ({ thread: null, collaborators: ["m2", "m4"], task: { ...c.task, files: [], labels: [], depends_on: [] } })],
		];
		variants.forEach(([f, over], k) => {
			if (!contexts.has(f)) return;
			const ctx = contexts.get(f);
			try {
				outputs.set(`${f.replace(".md.j2", "")}.variant${k}.md.j2`, renderChecked(env, f, headers.get(f), { ...ctx, ...(typeof over === "function" ? over(ctx) : over) }));
			} catch (e) {
				problems.push(`${f}: variant ${k} failed to render: ${e.message}`);
			}
		});
		for (const [f, out] of outputs) {
			if (/undefined|\[object Object\]/.test(out)) problems.push(`${f}: rendered output contains "undefined" or "[object Object]"`);
			if (/\n{3,}/.test(out)) problems.push(`${f}: rendered output has runs of blank lines`);
			if (/[ \t]+\n/.test(out)) problems.push(`${f}: rendered output has trailing spaces`);
		}
		const refusal = outputs.get("refusal.md.j2");
		if (refusal && !refusal.startsWith("Refused by the rulebook (")) problems.push('refusal.md.j2: must begin "Refused by the rulebook (<rule key>): " (T-2)');
		if (outDir) {
			fs.mkdirSync(outDir, { recursive: true });
			for (const [f, out] of outputs) fs.writeFileSync(path.join(outDir, f.replace(/\.j2$/, "")), `${out}\n`);
		}
	}

	if (problems.length) {
		console.error(`check_templates: ${problems.length} problem(s)`);
		for (const p of problems) console.error(`  - ${p}`);
		process.exit(1);
	}
	console.log(`check_templates: ok (${files.length} templates, ${playbookFiles.length} playbook files, ${cards.length} role cards, ${phrases.length} reserved phrases${nj ? `, ${rendered} rendered with nunjucks from ${nj.from}` : ""})`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
