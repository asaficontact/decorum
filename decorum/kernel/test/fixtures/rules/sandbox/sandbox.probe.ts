// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). Reports what a rule can reach, as notify texts `name=result`.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.probe",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": () => {
				const g = globalThis as any;
				const probe = (name: string, f: () => unknown) => {
					let r: string;
					try {
						r = String(f());
					} catch (e) {
						r = "threw " + (e as Error).name;
					}
					return notify(["probe"], `${name}=${r}`);
				};
				return [
					probe("process", () => typeof g.process),
					probe("require", () => typeof g.require),
					probe("fetch", () => typeof g.fetch),
					probe("setTimeout", () => typeof g.setTimeout),
					probe("structuredClone", () => typeof g.structuredClone),
					probe("Date", () => typeof g.Date),
					probe("eval", () => typeof g.eval),
					probe("Function", () => typeof g.Function),
					probe("Math.random", () => typeof (Math as any)["random"]), // `Math.random` is refused at load (R-10)
					probe("console", () => typeof g.console),
					probe("WebAssembly", () => typeof g.WebAssembly),
					probe("Intl", () => typeof g.Intl),
					probe("SharedArrayBuffer", () => typeof g.SharedArrayBuffer),
					probe("ArrayBuffer", () => typeof g.ArrayBuffer),
					probe("Atomics", () => typeof g.Atomics),
					probe("WeakRef", () => typeof g.WeakRef),
					probe("Promise", () => typeof g.Promise),
					probe("Array.fromAsync", () => typeof (Array as any).fromAsync),
					probe("this", function (this: unknown) {
						return typeof this;
					}),
					probe("globals", () => Object.getOwnPropertyNames(globalThis).filter((n) => n.startsWith("__")).sort().join(",")),
					probe("ctor", () => ({}).constructor.constructor("return typeof process")()),
					probe("arrowCtor", () => (() => 1).constructor("return 1")()),
					probe("globalCtor", () => g.constructor.constructor("return 1")()),
					probe("genCtor", () => function* () {}.constructor("return 1")),
					probe("allowCtor", () => (allow as any).constructor("return 1")()),
					probe("overwriteCall", () => {
						g.__call = () => "R{}";
						return "overwritten";
					}),
					probe("alloc1GB", () => new g.ArrayBuffer(2 ** 30).byteLength),
					probe("string1GB", () => "x".repeat(2 ** 30).length),
				];
			},
		},
	};
};
export default rule;
