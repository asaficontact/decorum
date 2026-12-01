// Hook-bus fixture rule for `plan.amend` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `plan.amend` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`).
// `plan.amend` accepts allow, refuse, defer, notify; it discards route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.plan_amend",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "defer", "notify", "route", "wrong", "long", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.plan_amend: allow.",
    refuse: "Fixture fx.plan_amend: refuse.",
    defer: "Fixture fx.plan_amend: defer to the manager.",
    notify: "Fixture fx.plan_amend: notify the manager.",
    route: "Fixture fx.plan_amend: route.",
    wrong: "Fixture fx.plan_amend: an effect the hook does not accept.",
    long: "Fixture fx.plan_amend: a refusal reason over RULE_TEXT_MAX_CHARS.",
    throw: "Fixture fx.plan_amend: throw.",
  },
  on: {
    "plan.amend": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.plan_amend refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.plan_amend asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.plan_amend saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.plan_amend throws on " + event.hook);
      return allow();
    },
  },
});
export default rule;
