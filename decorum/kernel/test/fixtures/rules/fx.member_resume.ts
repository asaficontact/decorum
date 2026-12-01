// Hook-bus fixture rule for `member.resume` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `member.resume` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`).
// `member.resume` accepts allow, refuse, notify; it discards defer, route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.member_resume",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long", "defer", "route", "throw"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.member_resume: allow.",
    refuse: "Fixture fx.member_resume: refuse.",
    notify: "Fixture fx.member_resume: notify the manager.",
    wrong: "Fixture fx.member_resume: an effect the hook does not accept.",
    long: "Fixture fx.member_resume: a refusal reason over RULE_TEXT_MAX_CHARS.",
    defer: "Fixture fx.member_resume: defer to the manager.",
    route: "Fixture fx.member_resume: route.",
    throw: "Fixture fx.member_resume: throw.",
  },
  on: {
    "member.resume": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.member_resume refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.member_resume asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.member_resume saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "throw") throw new Error("fx.member_resume throws on " + event.hook);
      return allow();
    },
  },
});
export default rule;
