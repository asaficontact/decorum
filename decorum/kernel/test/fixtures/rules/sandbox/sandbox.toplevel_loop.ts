// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). A loop at the top level of the file: load error.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

let spin = 0;
while (spin >= 0) spin++;

const rule: RuleFactory<boolean> = ({ allow }) => ({
	key: "sandbox.toplevel_loop",
	scope: ["forum"],
	enforcement: "prevented",
	value: { kind: "bool" },
	default: false,
	describe: () => "Sandbox fixture.",
	on: { "tool.call": () => allow() },
});
export default rule;
