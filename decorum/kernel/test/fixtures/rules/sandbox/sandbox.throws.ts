// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). Thrown values: an Error, a non-Error, an object whose message getter loops, unbounded recursion, a catastrophic regex.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.throws",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": (event) => {
				const loop = () => {
					let i = 0;
					while (i >= 0) i++;
					return "never";
				};
				const recurse = (n: number): number => recurse(n + 1) + 1;
				switch (event.tool) {
					case "error":
						throw new Error("boom");
					case "string":
						throw "a string";
					case "getter":
						throw { get message() { return loop(); } };
					case "recursion":
						return refuse(String(recurse(0)));
					case "regex":
						return refuse(String(/^(a+)+$/.test("a".repeat(40) + "b")));
					default:
						return allow();
				}
			},
		},
	};
};
export default rule;
