// Hook-bus fixture rule for `clock.tick` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `clock.tick` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`).
// `clock.tick` accepts notify; it discards refuse, defer, route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.clock_tick",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "defer", "notify", "route", "wrong", "long", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.clock_tick: allow.",
    refuse: "Fixture fx.clock_tick: refuse.",
    defer: "Fixture fx.clock_tick: defer to the manager.",
    notify: "Fixture fx.clock_tick: notify the manager.",
    route: "Fixture fx.clock_tick: route.",
    wrong: "Fixture fx.clock_tick: an effect the hook does not accept.",
    long: "Fixture fx.clock_tick: a refusal reason over RULE_TEXT_MAX_CHARS.",
    throw: "Fixture fx.clock_tick: throw.",
  },
  on: {
    "clock.tick": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.clock_tick refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.clock_tick asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.clock_tick saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.clock_tick throws on " + event.hook);
      return allow();
    },
    // M1 tests (hooks.test.ts) load this fixture as a rule that is active in a trial through tool.call
    "tool.call": () => allow(),
  },
});
export default rule;
