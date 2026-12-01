// Hook-bus fixture rule (W1.3, R-16a, Q-M1-3): one per hook raised from M1. Its value picks the effect it returns
// for `thread.read`: allow, refuse, notify (the manager), wrong (a route, which no M1 hook accepts: effect_not_accepted),
// long (a refusal reason over RULE_TEXT_MAX_CHARS) and state (notifies a digest of the state view). Used by test/hooks.test.ts; never part of a version.
import type { RuleFactory } from "../../../src/api.ts";

const rule: RuleFactory<string> = ({ allow, refuse, notify, route }) => ({
  key: "fx.thread_read",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long", "state"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.thread_read: allow.",
    refuse: "Fixture fx.thread_read: refuse.",
    notify: "Fixture fx.thread_read: notify.",
    wrong: "Fixture fx.thread_read: wrong.",
    long: "Fixture fx.thread_read: long.",
    state: "Fixture fx.thread_read: state.",
  },
  on: {
    "thread.read": (event, state, value) => {
      if (value === "refuse") return refuse("fx.thread_read refuses " + event.hook + " by " + event.actor.name);
      if (value === "notify") return notify(state.manager, "fx.thread_read saw " + event.hook + " by " + event.actor.name);
      if (value === "wrong") return route({ deliver: [], queue: [] }) as never;
      if (value === "long") return refuse("x".repeat(600));
      if (value === "state")
        return notify(state.manager, JSON.stringify({ decisions: state.decisions.map((d) => [d.rule, d.hook, d.effect, Object.hasOwn(d, "outcome")]), members: Object.values(state.members).map((m) => [m.name, m.state]), threads: Object.values(state.threads).map((t) => [t.id, t.type, t.posts]), limits: [state.limits.wall_clock_sec, state.rulebook.forum["visibility"] ?? null] }));
      return allow();
    },
  },
});
export default rule;
