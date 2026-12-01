// Sandbox fixture rule (M1 review, finding 3). Walks every object a rule can reach (the global object, its
// inputs, the effect constructors, and the prototypes of everything syntax or a built-in creates) and reports
// the ones that are not frozen, as notify texts `reached=<n>` and `unfrozen=<paths>`.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = (effects) => {
	const { notify } = effects;
	return {
		key: "sandbox.frozen",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": (event, state, value) => {
				const seen = new Set<unknown>();
				const unfrozen: string[] = [];
				const walk = (o: unknown, path: string): void => {
					if (o === null || (typeof o !== "object" && typeof o !== "function") || seen.has(o)) return;
					seen.add(o);
					if (!Object.isFrozen(o)) unfrozen.push(path);
					for (const k of Reflect.ownKeys(o as object)) {
						const d = Reflect.getOwnPropertyDescriptor(o as object, k)!;
						const p = `${path}.${String(k)}`;
						if ("value" in d) walk(d.value, p);
						else {
							walk(d.get, `${p}<get>`);
							walk(d.set, `${p}<set>`);
						}
					}
					walk(Object.getPrototypeOf(o), `${path}.<proto>`);
				};
				const g = globalThis as any;
				const it = (x: Iterable<unknown>) => (x as any)[Symbol.iterator]();
				const instances: [string, unknown][] = [
					["arrayIterator", [].values()],
					["stringIterator", it("")],
					["mapIterator", new Map().entries()],
					["setIterator", new Set().values()],
					["regexpStringIterator", "".matchAll(/x/g)],
					["iteratorFrom", typeof g.Iterator?.from === "function" ? g.Iterator.from({ next: () => ({ done: true, value: undefined }) }) : null],
					["iteratorHelper", typeof ([] as any).values().map === "function" ? ([] as any).values().map((x: unknown) => x) : null],
					["arguments", (function (this: unknown) {
						return arguments; // eslint-disable-line prefer-rest-params
					})()],
					["regexp", /x/],
					["error", new Error("x")],
					["typeError", (() => {
						try {
							(null as any).x;
						} catch (e) {
							return e;
						}
					})()],
					["boundFunction", (() => 0).bind(null)],
					["object", {}],
					["array", []],
					["symbol", Object(Symbol("s"))],
					["bigint", Object(1n)],
					["proxy", new Proxy({}, {})],
					["weakMap", new WeakMap()],
					["disposableStack", typeof g.DisposableStack === "function" ? new g.DisposableStack() : null],
				];
				walk(globalThis, "globalThis");
				walk(event, "event");
				walk(state, "state");
				walk(value, "value");
				walk(effects, "effects");
				// A fresh instance is the rule's own object; what it shares with every other call is its prototype chain.
				// (A generator's prototype is its generator function's own `prototype`; what it shares is the next one.)
				for (const [name, x] of instances) if (x !== null && x !== undefined) walk(Object.getPrototypeOf(x), `${name}.<proto>`);
				walk(Object.getPrototypeOf(Object.getPrototypeOf((function* () {})())), "generator.<proto>.<proto>");
				return [notify(["probe"], `reached=${seen.size}`), notify(["probe"], `unfrozen=${unfrozen.join(",")}`), notify(["probe"], `stack=${String(new Error("e").stack)}`)];
			},
		},
	};
};
export default rule;
