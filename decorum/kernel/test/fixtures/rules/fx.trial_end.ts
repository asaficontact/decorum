// Hook-bus fixture rule (W1.3, R-16a, Q-M1-3): one per hook raised from M1. Its value picks the effect it returns
// for `trial.end`: allow, refuse, notify (the manager), wrong (a route, which no M1 hook accepts: effect_not_accepted),
// long (a refusal reason over RULE_TEXT_MAX_CHARS). Used by test/hooks.test.ts; never part of a version.
import type { RuleFactory } from "../../../src/api.ts";

const rule: RuleFactory<string> = ({ allow, refuse, notify, route }) => ({
  key: "fx.trial_end",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.trial_end: allow.",
    refuse: "Fixture fx.trial_end: refuse.",
    notify: "Fixture fx.trial_end: notify.",
    wrong: "Fixture fx.trial_end: wrong.",
    long: "Fixture fx.trial_end: long.",
  },
  on: {
    "trial.end": (event, state, value) => {
      if (value === "refuse") return refuse("fx.trial_end refuses " + event.hook + " by " + event.actor.name);
      if (value === "notify") return notify(state.manager, "fx.trial_end saw " + event.hook + " by " + event.actor.name);
      if (value === "wrong") return route({ deliver: [], queue: [] }) as never;
      if (value === "long") return refuse("x".repeat(600));
      return allow();
    },
  },
});
export default rule;
