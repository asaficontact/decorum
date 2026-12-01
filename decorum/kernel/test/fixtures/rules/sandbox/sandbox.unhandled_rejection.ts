// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). A handler that rejects promises and drops them: a load error (`async`); without it, `Promise` is not defined (threw).
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.unhandled_rejection",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": () => {
				void Promise.reject(new Error("dropped"));
				void (async () => {
					throw new Error("dropped too");
				})();
				return allow();
			},
		},
	};
};
export default rule;
