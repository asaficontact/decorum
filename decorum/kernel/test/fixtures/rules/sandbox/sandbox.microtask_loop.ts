// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). A handler that tries to queue an endless chain of promise jobs: `Promise` is not on the allow-list, so threw.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.microtask_loop",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": () => {
				const spin = (): Promise<void> => Promise.resolve().then(spin);
				void spin();
				return allow();
			},
		},
	};
};
export default rule;
