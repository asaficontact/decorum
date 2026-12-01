// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). Effects the hook does not accept, malformed effects, and defers the kernel discards (F-11, F-14, F-17).
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.wrong_effect",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": () => [{ effect: "defer", approver: "manager", question: null }, { effect: "route", deliver: [], queue: [] }, { effect: "bogus" }, 42, refuse("kept")] as any,
			"message.route": () => notify(["manager"], "not on message.route") as any,
			"task.close": (event) => ({ effect: "defer", approver: event.task === "K2" ? "m2" : "manager", question: "close?" }) as any,
			"thread.join": () => ({ effect: "defer", approver: "manager", question: "join?" }),
		},
	};
};
export default rule;
