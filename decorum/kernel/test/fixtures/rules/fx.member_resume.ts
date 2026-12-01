// Hook-bus fixture rule (W1.3, R-16a, Q-M1-3): one per hook raised from M1. Its value picks the effect it returns
// for `member.resume`: allow, refuse, notify (the manager), wrong (a route, which no M1 hook accepts: effect_not_accepted),
// long (a refusal reason over RULE_TEXT_MAX_CHARS). Used by test/hooks.test.ts; never part of a version.
import type { RuleFactory } from "../../../src/api.ts";

const rule: RuleFactory<string> = ({ allow, refuse, notify, route }) => ({
  key: "fx.member_resume",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.member_resume: allow.",
    refuse: "Fixture fx.member_resume: refuse.",
    notify: "Fixture fx.member_resume: notify.",
    wrong: "Fixture fx.member_resume: wrong.",
    long: "Fixture fx.member_resume: long.",
  },
  on: {
    "member.resume": (event, state, value) => {
      if (value === "refuse") return refuse("fx.member_resume refuses " + event.hook + " by " + event.actor.name);
      if (value === "notify") return notify(state.manager, "fx.member_resume saw " + event.hook + " by " + event.actor.name);
      if (value === "wrong") return route({ deliver: [], queue: [] }) as never;
      if (value === "long") return refuse("x".repeat(600));
      return allow();
    },
  },
});
export default rule;
