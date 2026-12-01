// The kernel lints of phase 1 W1.9 (Q-M1-8, 02-architecture.md section 2, K-2, K-6, K-11), as functions over the
// TypeScript syntax tree of `src/**/*.ts`. Used by test/lint.test.ts and test/lint-end-state.test.ts. Not a test
// file itself (no `.test.ts`), so `node --test test/*.test.ts` does not run it on its own.

import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

export const KERNEL_DIR = resolve(dirname(fileURLToPath(import.meta.url)), "..");
export const SRC_DIR = join(KERNEL_DIR, "src");

/** Every kernel source file, as a `/`-separated path relative to `src/` (e.g. `tools/shared.ts`), sorted. */
export function srcFiles(): string[] {
	const out: string[] = [];
	const walk = (dir: string) => {
		for (const e of readdirSync(dir, { withFileTypes: true })) {
			const p = join(dir, e.name);
			if (e.isDirectory()) walk(p);
			else if (e.name.endsWith(".ts")) out.push(relative(SRC_DIR, p).split(sep).join("/"));
		}
	};
	walk(SRC_DIR);
	return out.sort();
}

export function parse(file: string, text?: string): ts.SourceFile {
	const body = text ?? readFileSync(join(SRC_DIR, file), "utf8");
	return ts.createSourceFile(file, body, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
}

function lineOf(sf: ts.SourceFile, node: ts.Node): number {
	return sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1;
}

// ---------------------------------------------------------------- the import graph

export interface ImportEdge {
	from: string;
	/** The module specifier as written. */
	spec: string;
	/** For a relative specifier: the target, relative to `src/` (`../x` when it leaves `src/`). Null for a bare or `node:` specifier. */
	target: string | null;
	/** True when the import is erased at run time (`import type`, `export type`, or only `type` specifiers). */
	typeOnly: boolean;
	line: number;
}

/** Every static import, re-export and dynamic `import()` of one source file. */
export function importsOf(file: string, text?: string): ImportEdge[] {
	const sf = parse(file, text);
	const edges: ImportEdge[] = [];
	const add = (node: ts.Node, specNode: ts.Expression | undefined, typeOnly: boolean) => {
		if (!specNode || !ts.isStringLiteralLike(specNode)) return;
		const spec = specNode.text;
		const target = spec.startsWith(".") ? relative(SRC_DIR, resolve(SRC_DIR, dirname(file), spec)).split(sep).join("/") : null;
		edges.push({ from: file, spec, target, typeOnly, line: lineOf(sf, node) });
	};
	const visit = (node: ts.Node) => {
		if (ts.isImportDeclaration(node)) {
			const c = node.importClause;
			let typeOnly = false;
			if (c) {
				if (c.isTypeOnly) typeOnly = true;
				else if (!c.name && c.namedBindings && ts.isNamedImports(c.namedBindings))
					typeOnly = c.namedBindings.elements.length > 0 && c.namedBindings.elements.every((e) => e.isTypeOnly);
			}
			add(node, node.moduleSpecifier, typeOnly);
		} else if (ts.isExportDeclaration(node) && node.moduleSpecifier) {
			let typeOnly = node.isTypeOnly;
			if (!typeOnly && node.exportClause && ts.isNamedExports(node.exportClause))
				typeOnly = node.exportClause.elements.length > 0 && node.exportClause.elements.every((e) => e.isTypeOnly);
			add(node, node.moduleSpecifier, typeOnly);
		} else if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) {
			add(node, node.moduleReference.expression, node.isTypeOnly);
		} else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
			add(node, node.arguments[0], false);
		} else if (ts.isImportTypeNode(node) && ts.isLiteralTypeNode(node.argument)) {
			add(node, node.argument.literal as ts.Expression, true);
		}
		ts.forEachChild(node, visit);
	};
	visit(sf);
	return edges;
}

export function importGraph(): ImportEdge[] {
	return srcFiles().flatMap((f) => importsOf(f));
}

export const show = (e: ImportEdge) => `src/${e.from}:${e.line} imports ${e.typeOnly ? "(type) " : ""}"${e.spec}"`;

/** True for `pi` and every other npm package (not `node:` builtins, not relative paths). */
export const isBare = (e: ImportEdge) => e.target === null && !e.spec.startsWith("node:");

/** The files reachable from `start` through imports of any kind (tsc follows type imports too), `start` included. */
export function importClosure(start: string, graph: ImportEdge[]): Set<string> {
	const seen = new Set<string>([start]);
	const queue = [start];
	while (queue.length) {
		const f = queue.shift()!;
		for (const e of graph) {
			if (e.from !== f || e.target === null || seen.has(e.target)) continue;
			seen.add(e.target);
			queue.push(e.target);
		}
	}
	return seen;
}

// ---------------------------------------------------------------- rule-key literals

/** The rule keys of v000-base0 (02-architecture.md K-12: today's keys in M1 to M3). */
export const PLAIN_RULE_KEYS: readonly string[] = ["visibility", "posting", "closing"];
/** Also the agent name and role of the manager, so a bare "authority" string is not a rule-key use. */
export const AMBIGUOUS_RULE_KEY = "authority";
export const BUDGET_SUBKEYS: readonly string[] = ["max_live_workers", "max_workers_total", "min_workers_total"];
export const DOTTED_RULE_KEYS: readonly string[] = BUDGET_SUBKEYS.map((k) => `budget.${k}`);
/** Property names through which a rulebook value is read. */
const RULE_PROPERTIES = new Set<string>([...PLAIN_RULE_KEYS, AMBIGUOUS_RULE_KEY, ...BUDGET_SUBKEYS]);
/** Property names that hold a rule key (a decision's `rule`, a declaration's `key`). */
const KEY_HOLDERS = new Set(["rule", "key"]);

/**
 * Files allowed to name rule keys (Q-M1-8, W1.9): `options.ts` (kernel options and the comparison modes' live-cap
 * accessor `maxLiveWorkers`), `rulebook.ts` (the legacy rulebook functions: parse, defaults, describe, workerRange,
 * legacyRulebookView), and `prompts.ts` (renders prompts from rule values until M4 moves that to templates; the
 * owner folded M2 into M4).
 */
export const RULE_KEY_ALLOWED_FILES: readonly string[] = ["options.ts", "prompts.ts", "rulebook.ts"];

export interface Finding {
	file: string;
	line: number;
	text: string;
	why: string;
}

const nameText = (n: ts.PropertyName | ts.MemberName | undefined): string | null =>
	n && (ts.isIdentifier(n) || ts.isPrivateIdentifier(n) || ts.isStringLiteralLike(n) || ts.isNumericLiteral(n)) ? n.text : null;

/** The last name of an expression: `rule` for `d.rule`, `x` for `x`, null otherwise. */
function lastName(e: ts.Expression): string | null {
	if (ts.isIdentifier(e)) return e.text;
	if (ts.isPropertyAccessExpression(e)) return e.name.text;
	if (ts.isElementAccessExpression(e) && ts.isStringLiteralLike(e.argumentExpression)) return e.argumentExpression.text;
	return null;
}

/**
 * Uses of a rule key in one file. What counts (and why it avoids false positives):
 *  - reading a rule value: `x.visibility`, `x.authority`, `x.budget.max_live_workers`, `x["posting"]`, and
 *    destructuring `{ closing } = rb`, `{ max_workers_total } = rb.budget`. Object-literal keys (writes, e.g. the
 *    CLI's budget overrides in main.ts) and interface members are not reads and are not flagged;
 *  - a dotted budget key (`"budget.max_live_workers"` ...) inside any string or template text: unambiguous;
 *  - the strings "visibility", "posting", "closing" anywhere (no other meaning in the kernel);
 *  - the string "authority" only where it is a rule key: as an index (`x["authority"]`), as the value of a
 *    `rule:` or `key:` property, or compared with an expression ending in `.rule` or `.key`. Elsewhere "authority"
 *    is the manager's agent name or role and is not flagged.
 * Comments are not in the syntax tree, so they never count.
 */
export function ruleKeyUses(file: string, text?: string): Finding[] {
	const sf = parse(file, text);
	const out: Finding[] = [];
	const flag = (node: ts.Node, why: string) => out.push({ file, line: lineOf(sf, node), text: node.getText(sf).slice(0, 80), why });
	const visit = (node: ts.Node) => {
		if (ts.isPropertyAccessExpression(node) && RULE_PROPERTIES.has(node.name.text)) flag(node, "reads a rule value by property");
		else if (ts.isElementAccessExpression(node) && ts.isStringLiteralLike(node.argumentExpression) && RULE_PROPERTIES.has(node.argumentExpression.text))
			flag(node, "reads a rule value by index");
		else if (ts.isBindingElement(node) && ts.isObjectBindingPattern(node.parent)) {
			const prop = nameText(node.propertyName) ?? (ts.isIdentifier(node.name) ? node.name.text : null);
			if (prop !== null && RULE_PROPERTIES.has(prop)) flag(node, "destructures a rule value");
		} else if (ts.isStringLiteralLike(node) || ts.isTemplateHead(node) || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) {
			const s = node.text;
			const dotted = DOTTED_RULE_KEYS.find((k) => s.includes(k));
			if (dotted) flag(node, `names the rule key ${dotted}`);
			else if (ts.isStringLiteralLike(node) && PLAIN_RULE_KEYS.includes(s)) flag(node, `names the rule key ${s}`);
			else if (ts.isStringLiteralLike(node) && s === AMBIGUOUS_RULE_KEY && isRuleKeyPosition(node)) flag(node, "names the rule key authority");
		}
		ts.forEachChild(node, visit);
	};
	visit(sf);
	return out;
}

function isRuleKeyPosition(lit: ts.StringLiteralLike): boolean {
	const p = lit.parent;
	if (ts.isPropertyAssignment(p) && p.initializer === lit) {
		const n = nameText(p.name);
		return n !== null && KEY_HOLDERS.has(n);
	}
	if (ts.isBinaryExpression(p)) {
		const op = p.operatorToken.kind;
		const eq = [ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsToken];
		if (!eq.includes(op)) return false;
		const other = p.left === lit ? p.right : p.left;
		const n = lastName(other);
		return n !== null && KEY_HOLDERS.has(n);
	}
	if (ts.isCaseClause(p) && ts.isSwitchStatement(p.parent.parent)) {
		const n = lastName(p.parent.parent.expression);
		return n !== null && KEY_HOLDERS.has(n);
	}
	return false;
}

export const showFinding = (f: Finding) => `src/${f.file}:${f.line} ${f.why}: ${f.text}`;

/** Rule-key uses in every kernel source file outside the allowed files. */
export function ruleKeyViolations(): Finding[] {
	return srcFiles()
		.filter((f) => !RULE_KEY_ALLOWED_FILES.includes(f))
		.flatMap((f) => ruleKeyUses(f));
}
