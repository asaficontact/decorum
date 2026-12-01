// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). Tries to mutate its inputs, the intrinsics and the global object, and to keep state between calls.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.mutate",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": (event, state) => {
				const g = globalThis as any;
				const attempt = (name: string, f: () => void) => {
					try {
						f();
						return notify(["probe"], `${name}=changed`);
					} catch (e) {
						return notify(["probe"], `${name}=${(e as Error).name}`);
					}
				};
				return [
					attempt("event", () => {
						(event as any).tool = "changed";
					}),
					attempt("eventNested", () => {
						(event.actor as any).name = "changed";
					}),
					attempt("state", () => {
						(state as any).manager = "changed";
					}),
					attempt("stateNested", () => {
						(state.members as any).m9 = {};
					}),
					attempt("helper", () => {
						(state as any).task = () => null;
					}),
					attempt("objectPrototype", () => {
						(Object.prototype as any).polluted = 1;
					}),
					attempt("arrayPrototype", () => {
						(Array.prototype as any).includes = () => true;
					}),
					attempt("prepareStackTrace", () => {
						(Error as any).prepareStackTrace = () => "x";
					}),
					attempt("stackTraceLimit", () => {
						(Error as any).stackTraceLimit = 10;
					}),
					attempt("functionPrototype", () => {
						(Object.getPrototypeOf(() => 1) as any).call = () => 1; // Function.prototype (the name is refused at load, R-10)
					}),
					attempt("newGlobal", () => {
						g.counter = (g.counter ?? 0) + 1;
					}),
					attempt("mathGlobal", () => {
						g.Math = {};
					}),
					attempt("deleteJSON", () => {
						if (!delete g.JSON) throw new TypeError("not deleted");
					}),
				];
			},
		},
	};
};
export default rule;
