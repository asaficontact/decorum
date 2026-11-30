// BR-5.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse, defer }) => ({
  key: "plan.amend",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["manager", "propose", "any"] },
  default: "manager",
  describe: {
    manager: "Plan changes: the manager changes the plan; a member's change is refused.",
    propose: "Plan changes: a member may propose a change to the plan; the manager approves or rejects it.",
    any: "Plan changes: anyone may change the plan.",
  },
  on: {
    "plan.amend": (event, state, value) => {
      if (event.actor.role === "manager" || value === "any") return allow();
      if (value === "propose" && !event.approved) return defer(state.manager, `Accept the change ${event.change.kind}?`);
      if (value === "manager") return refuse("The manager changes the plan. Ask the manager in a post.");
      return allow();
    },
  },
});
export default rule;
