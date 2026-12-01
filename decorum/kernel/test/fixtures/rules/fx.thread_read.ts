// Hook-bus fixture rule for `thread.read` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `thread.read` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`), state (a digest of the state view).
// `thread.read` accepts allow, refuse, notify; it discards defer, route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.thread_read",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long", "state", "defer", "route", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.thread_read: allow.",
    refuse: "Fixture fx.thread_read: refuse.",
    notify: "Fixture fx.thread_read: notify the manager.",
    wrong: "Fixture fx.thread_read: an effect the hook does not accept.",
    long: "Fixture fx.thread_read: a refusal reason over RULE_TEXT_MAX_CHARS.",
    state: "Fixture fx.thread_read: state.",
    defer: "Fixture fx.thread_read: defer to the manager.",
    route: "Fixture fx.thread_read: route.",
    throw: "Fixture fx.thread_read: throw.",
  },
  on: {
    "thread.read": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.thread_read refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.thread_read asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.thread_read saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.thread_read throws on " + event.hook);
      if (value === "state")
        return notify(state.manager, JSON.stringify({ decisions: state.decisions.map((d) => [d.rule, d.hook, d.effect, Object.hasOwn(d, "outcome")]), members: Object.values(state.members).map((m) => [m.name, m.state]), threads: Object.values(state.threads).map((t) => [t.id, t.type, t.posts]), limits: [state.limits.wall_clock_sec, state.rulebook.forum["visibility"] ?? null] }));
      return allow();
    },
  },
});
export default rule;
