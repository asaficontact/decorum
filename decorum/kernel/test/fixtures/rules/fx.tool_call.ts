// Hook-bus fixture rule (W1.3, R-16a, Q-M1-3): one per hook raised from M1. Its value picks the effect it returns
// for `tool.call`: allow, refuse, notify (the manager), wrong (a route, which no M1 hook accepts: effect_not_accepted),
// long (a refusal reason over RULE_TEXT_MAX_CHARS). Used by test/hooks.test.ts; never part of a version.
import type { RuleFactory } from "../../../src/api.ts";

const rule: RuleFactory<string> = ({ allow, refuse, notify, route }) => ({
  key: "fx.tool_call",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.tool_call: allow.",
    refuse: "Fixture fx.tool_call: refuse.",
    notify: "Fixture fx.tool_call: notify.",
    wrong: "Fixture fx.tool_call: wrong.",
    long: "Fixture fx.tool_call: long.",
  },
  on: {
    "tool.call": (event, state, value) => {
      if (value === "refuse") return refuse("fx.tool_call refuses " + event.hook + " by " + event.actor.name);
      if (value === "notify") return notify(state.manager, "fx.tool_call saw " + event.hook + " by " + event.actor.name);
      if (value === "wrong") return route({ deliver: [], queue: [] }) as never;
      if (value === "long") return refuse("x".repeat(600));
      return allow();
    },
  },
});
export default rule;
