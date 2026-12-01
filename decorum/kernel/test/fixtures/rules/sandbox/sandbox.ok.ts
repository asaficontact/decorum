// Sandbox fixture rule (W1.4, Q-M1-4, Q-M1-5; spike-rule-sandbox.md hostile probes). A well-behaved rule: refuses the manager's write when on, notifies on trial.start, reroutes on message.route.
// Loaded only through the sandbox by test/sandbox.test.ts, never by a version.
import type { RuleFactory } from "../../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow, refuse, notify }) => {
	return {
		key: "sandbox.ok",
		scope: ["forum"],
		enforcement: "prevented",
		value: { kind: "bool" },
		default: false,
		describe: (value) => (value ? "Sandbox fixture: on." : "Sandbox fixture: off."),
		on: {
			"tool.call": (event, _state, value) => (value && event.tool === "write" ? refuse(`no write by ${event.actor.name}`) : allow()),
			"trial.start": (_event, state) => notify([state.manager], `started at ${state.clock.now}`),
			"message.route": (event) => ({ effect: "route", deliver: [...event.routing.queue], queue: [...event.routing.deliver] }),
			"clock.tick": () => allow(),
		},
	};
};
export default rule;
