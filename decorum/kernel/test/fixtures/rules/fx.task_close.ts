// Hook-bus fixture rule (W1.3, R-16a, Q-M1-3): one per hook raised from M1. Its value picks the effect it returns
// for `task.close`: allow, refuse, notify (the manager), wrong (a route, which no M1 hook accepts: effect_not_accepted),
// long (a refusal reason over RULE_TEXT_MAX_CHARS) and defer (to the manager). Used by test/hooks.test.ts; never part of a version.
import type { RuleFactory } from "../../../src/api.ts";

const rule: RuleFactory<string> = ({ allow, refuse, notify, route, defer }) => ({
  key: "fx.task_close",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long", "defer"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.task_close: allow.",
    refuse: "Fixture fx.task_close: refuse.",
    notify: "Fixture fx.task_close: notify.",
    wrong: "Fixture fx.task_close: wrong.",
    long: "Fixture fx.task_close: long.",
    defer: "Fixture fx.task_close: defer.",
  },
  on: {
    "task.close": (event, state, value) => {
      if (value === "refuse") return refuse("fx.task_close refuses " + event.hook + " by " + event.actor.name);
      if (value === "notify") return notify(state.manager, "fx.task_close saw " + event.hook + " by " + event.actor.name);
      if (value === "wrong") return route({ deliver: [], queue: [] }) as never;
      if (value === "long") return refuse("x".repeat(600));
      if (value === "defer") return defer(state.manager, "fx.task_close asks the manager");
      return allow();
    },
  },
});
export default rule;
