// The template environment of forum mode (P1 04 section 2, TP-1 to TP-4; W2.1, W2.2, W2.5).
//
// Every text the kernel sends an agent in forum mode is a Nunjucks template in decorum/prompts/<name>.md.j2.
// Each template begins, at byte 0, with a comment that declares its variables (TP-3):
//
//   {#
//   decorum-template: brief.md.j2
//   Rendered for: ... (free text)
//   @var task: {id: string, title: string, files: list[string]} -- The task that starts.
//   @var thread: {id: string, type: string}|null -- The task's thread, or null when it has none.
//   -#}
//
// - The comment closes with `-#}`, which drops the newline after it.
// - One declaration per line: `@var <name>: <type> -- <meaning>`; the name matches [a-z_][a-z0-9_]*.
// - Types: string, int, bool, null, list[<type>], {<field>: <type>, ...} and unions <type>|<type>. Object
//   fields are exact: the context object has every declared field and no other.
// - Declared names are the template's top-level context keys; loop and `set` names are local.
//
// Rendering (TP-2): one Environment with autoescape off, throwOnUndefined, trimBlocks and lstripBlocks. Before
// rendering, the context is checked against the header: a missing or extra key, or a value of the wrong type,
// throws naming it. Nunjucks alone is not enough: throwOnUndefined fires only when an undefined value is printed,
// not in `{% if %}` or `{% for %}`. The result is stripped of trailing whitespace (files end with a newline).
//
// Only the TP-1 subset is used (`{{ }}`, if/elif/else, for, set, the filters join, trim, length, default, and
// loop.*), and no include: the reference guide is rendered first and passed in as text. The static check of
// that subset is a test (test/templates/check.ts, test/templates.test.ts), not run-time code.

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/** decorum/prompts, next to kernel/ both in the repository and in the container (/installed-agent/decorum/prompts). */
export const PROMPTS_DIR = fileURLToPath(new URL("../../prompts/", import.meta.url));

// ---------------------------------------------------------------------------------------------------------------
// Types of the header

export type TemplateType =
	| { readonly kind: "string" | "int" | "bool" | "null" }
	| { readonly kind: "list"; readonly of: TemplateType }
	| { readonly kind: "object"; readonly fields: ReadonlyMap<string, TemplateType> }
	| { readonly kind: "union"; readonly alts: readonly TemplateType[] };

export interface TemplateVar {
	readonly type: TemplateType;
	readonly typeText: string;
	readonly meaning: string;
}

export interface TemplateHeader {
	/** Declared variables, in header order. */
	readonly vars: ReadonlyMap<string, TemplateVar>;
	/** Offset of the first byte after the header comment. */
	readonly bodyStart: number;
	/** The file name the `decorum-template:` line names, or null. */
	readonly name: string | null;
	readonly errors: readonly string[];
}

const VAR_RE = /^@var\s+([a-z_][a-z0-9_]*)\s*:\s*(.+?)\s+--\s+(\S.*)$/;

/** Parses the variable header, the comment that opens the file. Problems are listed in `errors`, never thrown. */
export function parseHeader(text: string): TemplateHeader {
	const errors: string[] = [];
	const vars = new Map<string, TemplateVar>();
	if (!text.startsWith("{#")) return { vars, bodyStart: 0, name: null, errors: ["the file does not begin with the variable header comment ({#)"] };
	const end = text.indexOf("#}");
	if (end < 0) return { vars, bodyStart: 0, name: null, errors: ["the variable header comment is not closed"] };
	if (text[end - 1] !== "-") errors.push('the variable header must close with "-#}" so the newline after it is not rendered');
	let name: string | null = null;
	for (const raw of text.slice(2, end - 1).split("\n")) {
		const line = raw.trim();
		const nm = /^decorum-template:\s*(\S+)/.exec(line);
		if (nm) name = nm[1]!;
		if (!line.startsWith("@var")) continue;
		const m = VAR_RE.exec(line);
		if (!m) {
			errors.push(`malformed declaration: ${line}`);
			continue;
		}
		const [, vname, typeText, meaning] = m as unknown as [string, string, string, string];
		if (vars.has(vname)) errors.push(`variable "${vname}" is declared twice`);
		try {
			vars.set(vname, { type: parseType(typeText), typeText, meaning });
		} catch (e) {
			errors.push(`variable "${vname}": ${(e as Error).message}`);
		}
	}
	if (name === null) errors.push('the header has no "decorum-template: <file>" line');
	return { vars, bodyStart: end + 2, name, errors };
}

/** Type grammar: union := alt ("|" alt)*; alt := string | int | bool | null | list[union] | { name: union, ... }. */
export function parseType(src: string): TemplateType {
	let i = 0;
	const ws = () => {
		while (i < src.length && /\s/.test(src[i]!)) i++;
	};
	const expect = (s: string) => {
		ws();
		if (!src.startsWith(s, i)) throw new Error(`type "${src}": expected "${s}" at ${i}`);
		i += s.length;
	};
	const ident = (): string => {
		ws();
		const m = /^[a-z_][a-z0-9_]*/.exec(src.slice(i));
		if (!m) throw new Error(`type "${src}": expected a name at ${i}`);
		i += m[0].length;
		return m[0];
	};
	const union = (): TemplateType => {
		const alts = [alt()];
		for (ws(); src[i] === "|"; ws()) {
			i++;
			alts.push(alt());
		}
		return alts.length === 1 ? alts[0]! : { kind: "union", alts };
	};
	const alt = (): TemplateType => {
		ws();
		if (src[i] === "{") {
			i++;
			const fields = new Map<string, TemplateType>();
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
		if (name === "string" || name === "int" || name === "bool" || name === "null") return { kind: name };
		throw new Error(`type "${src}": unknown type "${name}"`);
	};
	const t = union();
	ws();
	if (i !== src.length) throw new Error(`type "${src}": unexpected text at ${i}`);
	return t;
}

/** The type without its null alternative (what a field read sees after `{% if x %}`). */
export function nonNull(t: TemplateType | null): TemplateType | null {
	if (t === null || t.kind !== "union") return t;
	const rest = t.alts.filter((a) => a.kind !== "null");
	return rest.length === 1 ? rest[0]! : { kind: "union", alts: rest };
}

/** Checks a context value against a declared type; returns the problems, each naming the path. */
export function checkValue(type: TemplateType, value: unknown, where: string): string[] {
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
			const out: string[] = [];
			for (const [f, ft] of type.fields) {
				if (!(f in value)) out.push(`${where}.${f}: missing`);
				else out.push(...checkValue(ft, (value as Record<string, unknown>)[f], `${where}.${f}`));
			}
			for (const f of Object.keys(value)) if (!type.fields.has(f)) out.push(`${where}.${f}: not declared`);
			return out;
		}
		case "union":
			for (const a of type.alts) if (checkValue(a, value, where).length === 0) return [];
			return [`${where}: matches none of the declared alternatives (${type.alts.map(typeText).join("|")})`];
	}
}

function typeText(t: TemplateType): string {
	switch (t.kind) {
		case "list":
			return `list[${typeText(t.of)}]`;
		case "object":
			return `{${[...t.fields].map(([f, ft]) => `${f}: ${typeText(ft)}`).join(", ")}}`;
		case "union":
			return t.alts.map(typeText).join("|");
		default:
			return t.kind;
	}
}

/** A context that does not match a template's header (missing, extra or mistyped variable). */
export class TemplateContextError extends Error {
	constructor(message: string) {
		super(message);
		this.name = "TemplateContextError";
	}
}

/**
 * The check every render makes first: the context has exactly the declared keys, each of its declared type.
 * Throws TemplateContextError naming the template and the variable (`missing variable "task"`).
 */
export function assertContext(templateName: string, header: TemplateHeader, ctx: object): void {
	for (const name of header.vars.keys()) if (!(name in ctx)) throw new TemplateContextError(`${templateName}: missing variable "${name}"`);
	for (const key of Object.keys(ctx)) if (!header.vars.has(key)) throw new TemplateContextError(`${templateName}: variable "${key}" is not declared in the template's header`);
	for (const [name, v] of header.vars) {
		const problems = checkValue(v.type, (ctx as Record<string, unknown>)[name], name);
		if (problems.length) throw new TemplateContextError(`${templateName}: variable "${name}" does not match its declared type ${v.typeText}: ${problems.join("; ")}`);
	}
}

// ---------------------------------------------------------------------------------------------------------------
// The environment

interface NunjucksEnvironment {
	render(name: string, ctx: object): string;
}
interface NunjucksModule {
	Environment: new (loader: unknown, opts: object) => NunjucksEnvironment;
	FileSystemLoader: new (dir: string, opts?: object) => unknown;
}

let nunjucksModule: NunjucksModule | null = null;
function nunjucks(): NunjucksModule {
	// Loaded on first use, like the YAML parser in registry.ts, so importing this module needs no node_modules.
	nunjucksModule ??= createRequire(import.meta.url)("nunjucks") as NunjucksModule;
	return nunjucksModule;
}

/** One template folder with the TP-2 environment; headers are read once per template. */
export class TemplateEnv {
	readonly dir: string;
	private readonly env: NunjucksEnvironment;
	private readonly headers = new Map<string, TemplateHeader>();

	constructor(dir: string = PROMPTS_DIR) {
		this.dir = dir;
		const nj = nunjucks();
		this.env = new nj.Environment(new nj.FileSystemLoader(dir), { autoescape: false, throwOnUndefined: true, trimBlocks: true, lstripBlocks: true });
	}

	/** The parsed header of `<file>`; a header with problems throws (a broken template is a start-up error). */
	header(file: string): TemplateHeader {
		let h = this.headers.get(file);
		if (h === undefined) {
			h = parseHeader(readFileSync(join(this.dir, file), "utf8"));
			if (h.errors.length) throw new Error(`${file}: bad variable header: ${h.errors.join("; ")}`);
			if (h.name !== file) throw new Error(`${file}: the header's decorum-template line names ${JSON.stringify(h.name)}`);
			this.headers.set(file, h);
		}
		return h;
	}

	/** Checks the context against the header, renders, and strips trailing whitespace. */
	render(file: string, ctx: object): string {
		assertContext(file, this.header(file), ctx);
		return this.env.render(file, ctx).trimEnd();
	}
}
