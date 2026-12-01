// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). Return values that try to run code outside the timeout: getters, Proxies, toJSON, toString, thenables.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.hostile_returns",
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
				switch (event.tool) {
					case "getter":
						return { effect: "refuse", get reason() { return loop(); } } as any;
					case "proxy":
						return new Proxy({}, { get: () => loop() }) as any;
					case "tojson":
						return { effect: "refuse", reason: "kept", toJSON: loop } as any;
					case "tostring":
						return { effect: "refuse", reason: { toString: loop } } as any;
					case "thenable":
						return { then: (resolve: (x: unknown) => void) => resolve(allow()) } as any;
					case "function_field":
						return { effect: "refuse", reason: "plain", extra: () => 1 } as any;
					case "huge_text":
						return refuse("x".repeat(10_000_000));
					case "huge_list":
						return Array.from({ length: 100_000 }, () => allow());
					default:
						return allow();
				}
			},
		},
	};
};
export default rule;
