// Hook-bus fixture rule for `trial.start` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `trial.start` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`).
// `trial.start` accepts notify; it discards refuse, defer, route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.trial_start",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "defer", "notify", "route", "wrong", "long", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.trial_start: allow.",
    refuse: "Fixture fx.trial_start: refuse.",
    defer: "Fixture fx.trial_start: defer to the manager.",
    notify: "Fixture fx.trial_start: notify the manager.",
    route: "Fixture fx.trial_start: route.",
    wrong: "Fixture fx.trial_start: an effect the hook does not accept.",
    long: "Fixture fx.trial_start: a refusal reason over RULE_TEXT_MAX_CHARS.",
    throw: "Fixture fx.trial_start: throw.",
  },
  on: {
    "trial.start": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.trial_start refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.trial_start asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.trial_start saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.trial_start throws on " + event.hook);
      return allow();
    },
  },
});
export default rule;
