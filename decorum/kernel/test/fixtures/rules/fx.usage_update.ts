// Hook-bus fixture rule for `usage.update` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `usage.update` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`).
// `usage.update` accepts notify; it discards refuse, defer, route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.usage_update",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "defer", "notify", "route", "wrong", "long", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.usage_update: allow.",
    refuse: "Fixture fx.usage_update: refuse.",
    defer: "Fixture fx.usage_update: defer to the manager.",
    notify: "Fixture fx.usage_update: notify the manager.",
    route: "Fixture fx.usage_update: route.",
    wrong: "Fixture fx.usage_update: an effect the hook does not accept.",
    long: "Fixture fx.usage_update: a refusal reason over RULE_TEXT_MAX_CHARS.",
    throw: "Fixture fx.usage_update: throw.",
  },
  on: {
    "usage.update": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.usage_update refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.usage_update asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.usage_update saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.usage_update throws on " + event.hook);
      return allow();
    },
  },
});
export default rule;
