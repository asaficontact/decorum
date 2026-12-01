// The kernel lints of phase 1 W1.9 (Q-M1-8, 02-architecture.md section 2, K-2, K-6, K-11), as functions over the
// TypeScript syntax tree of `src/**/*.ts`. Used by test/lint.test.ts and test/lint-end-state.test.ts. Not a test
// file itself (no `.test.ts`), so `node --test test/*.test.ts` does not run it on its own.

import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { HOOKS } from "../src/api.ts";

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

/** The rule keys of v000-base (base-1; layouts.md 2.2: a rule file is named after its key). */
export const RULE_KEYS: readonly string[] = readdirSync(join(KERNEL_DIR, "..", "versions", "v000-base", "rules"))
	.filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts"))
	.map((f) => f.slice(0, -3))
	.sort();
/**
 * The rule keys that are not also hook names (ten base-1 keys equal the hook they act on: `task.close`, `trial.end`,
 * ...; the kernel raises those hooks by name, so a bare string of one is not a rule-key use).
 */
export const NON_HOOK_RULE_KEYS: readonly string[] = RULE_KEYS.filter((k) => !(HOOKS as readonly string[]).includes(k));

/**
 * Files allowed to name rule keys (Q-M1-8, W1.9; brief section 3 "Lints"): `options.ts` only (the kernel options,
 * the comparison modes' legacy view `comparisonRulebook` and the cross-key check R-22).
 */
export const RULE_KEY_ALLOWED_FILES: readonly string[] = ["options.ts"];

export interface Finding {
	file: string;
	line: number;
	text: string;
	why: string;
}

/** The last name of an expression: `forum` for `rb.forum`, `x` for `x`, null otherwise. */
function lastName(e: ts.Expression): string | null {
	if (ts.isIdentifier(e)) return e.text;
	if (ts.isPropertyAccessExpression(e)) return e.name.text;
	if (ts.isElementAccessExpression(e) && ts.isStringLiteralLike(e.argumentExpression)) return e.argumentExpression.text;
	return null;
}

/** Is `e` a rulebook section of rule values: `<x>.forum`, or one thread type of `<x>.thread_types` (by index or name)? */
function isRuleSection(e: ts.Expression): boolean {
	if (lastName(e) === "forum") return true;
	return (ts.isElementAccessExpression(e) || ts.isPropertyAccessExpression(e)) && lastName(e.expression) === "thread_types";
}

/**
 * Uses of a rule key in one file (base-1, from M4). What counts (and why it avoids false positives):
 *  - reading a rule value from a rulebook section: `rb.forum["task.close"]`, `forum["team.max"]`,
 *    `rb.thread_types[type]["thread.join"]`, `rb.thread_types.work["thread.notify"]`, for every rule key;
 *  - a string that is a rule key not also a hook name (`"team.max_live"`, `"manager.edits"`, `"task.files"`, ...),
 *    as a decision's `rule`, a comparison, an argument. A key that equals a hook name (`"task.close"`) is not
 *    flagged as a bare string: the kernel raises that hook by name. Object-literal keys (a default rulebook's
 *    entries) are writes, not reads, and are not flagged; nor is a key inside longer text (`--set` arguments, usage
 *    and error text). Kernel option keys (`member.idle_turns`, `workspace`, ...) are the kernel's, not rule keys.
 * Comments are not in the syntax tree, so they never count.
 */
export function ruleKeyUses(file: string, text?: string): Finding[] {
	const sf = parse(file, text);
	const out: Finding[] = [];
	const flag = (node: ts.Node, why: string) => out.push({ file, line: lineOf(sf, node), text: node.getText(sf).slice(0, 80), why });
	const visit = (node: ts.Node) => {
		if (ts.isElementAccessExpression(node) && ts.isStringLiteralLike(node.argumentExpression) && RULE_KEYS.includes(node.argumentExpression.text) && isRuleSection(node.expression))
			flag(node, "reads a rule value");
		else if (ts.isStringLiteralLike(node) && NON_HOOK_RULE_KEYS.includes(node.text)) {
			const objectKey = ts.isPropertyAssignment(node.parent) && node.parent.name === node;
			const sectionRead = ts.isElementAccessExpression(node.parent) && isRuleSection(node.parent.expression);
			if (!objectKey && !sectionRead) flag(node, `names the rule key ${node.text}`);
		}
		ts.forEachChild(node, visit);
	};
	visit(sf);
	return out;
}

export const showFinding = (f: Finding) => `src/${f.file}:${f.line} ${f.why}: ${f.text}`;

/** Rule-key uses in every kernel source file outside the allowed files. */
export function ruleKeyViolations(): Finding[] {
	return srcFiles()
		.filter((f) => !RULE_KEY_ALLOWED_FILES.includes(f))
		.flatMap((f) => ruleKeyUses(f));
}
