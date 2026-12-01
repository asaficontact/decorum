// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). Allocates without bound: vm cannot cap memory (spike Q5); stopped by the timeout or, under a small heap, the process aborts.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.alloc_bomb",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": () => {
				const keep: number[][] = [];
				let i = 0;
				while (i >= 0) {
					keep.push(new Array(100_000).fill(i));
					i++;
				}
				return allow();
			},
		},
	};
};
export default rule;
