// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). A handler for a hook M1 never raises (clock.tick): loads, never called by the kernel.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.declared_only",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"clock.tick": () => notify(["manager"], "tick"),
		},
	};
};
export default rule;
