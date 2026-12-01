// Hook-bus fixture rule for `thread.create` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `thread.create` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`).
// `thread.create` accepts allow, refuse, defer, notify; it discards route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.thread_create",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "defer", "notify", "route", "wrong", "long", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.thread_create: allow.",
    refuse: "Fixture fx.thread_create: refuse.",
    defer: "Fixture fx.thread_create: defer to the manager.",
    notify: "Fixture fx.thread_create: notify the manager.",
    route: "Fixture fx.thread_create: route.",
    wrong: "Fixture fx.thread_create: an effect the hook does not accept.",
    long: "Fixture fx.thread_create: a refusal reason over RULE_TEXT_MAX_CHARS.",
    throw: "Fixture fx.thread_create: throw.",
  },
  on: {
    "thread.create": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.thread_create refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.thread_create asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.thread_create saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.thread_create throws on " + event.hook);
      return allow();
    },
  },
});
export default rule;
