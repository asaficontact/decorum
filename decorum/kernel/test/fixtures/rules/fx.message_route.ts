// Hook-bus fixture rule for `message.route` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `message.route` does not accept: refuse), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`).
// `message.route` accepts route; it discards refuse, defer, notify (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.message_route",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "defer", "notify", "route", "wrong", "long", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.message_route: allow.",
    refuse: "Fixture fx.message_route: refuse.",
    defer: "Fixture fx.message_route: defer to the manager.",
    notify: "Fixture fx.message_route: notify the manager.",
    route: "Fixture fx.message_route: route.",
    wrong: "Fixture fx.message_route: an effect the hook does not accept.",
    long: "Fixture fx.message_route: a refusal reason over RULE_TEXT_MAX_CHARS.",
    throw: "Fixture fx.message_route: throw.",
  },
  on: {
    "message.route": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.message_route refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.message_route asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.message_route saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [...new Set([...event.routing.deliver, ...event.routing.queue])], queue: [] }));
      if (value === "wrong") return out(refuse("fx.message_route: route is the only effect message.route accepts"));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.message_route throws on " + event.hook);
      return allow();
    },
  },
});
export default rule;
