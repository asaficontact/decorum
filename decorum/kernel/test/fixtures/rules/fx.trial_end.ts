// Hook-bus fixture rule for `trial.end` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `trial.end` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`).
// `trial.end` accepts allow, refuse, notify; it discards defer, route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.trial_end",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long", "defer", "route", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.trial_end: allow.",
    refuse: "Fixture fx.trial_end: refuse.",
    notify: "Fixture fx.trial_end: notify the manager.",
    wrong: "Fixture fx.trial_end: an effect the hook does not accept.",
    long: "Fixture fx.trial_end: a refusal reason over RULE_TEXT_MAX_CHARS.",
    defer: "Fixture fx.trial_end: defer to the manager.",
    route: "Fixture fx.trial_end: route.",
    throw: "Fixture fx.trial_end: throw.",
  },
  on: {
    "trial.end": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.trial_end refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.trial_end asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.trial_end saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.trial_end throws on " + event.hook);
      return allow();
    },
  },
});
export default rule;
