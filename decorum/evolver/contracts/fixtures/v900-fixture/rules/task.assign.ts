// BR-6.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "task.assign",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["manager", "self_claim"] },
  default: "manager",
  describe: {
    manager: "Assignment: the manager assigns every task; members do not claim tasks.",
    self_claim: "Assignment: a member may claim a pending task that has no owner.",
  },
  on: {
    "task.assign": (event, state, value) => {
      if (event.actor.role === "manager" || !event.claim) return allow();
      if (value === "manager") return refuse("Tasks are assigned by the manager. Ask the manager for this task.");
      const task = event.task === null ? null : state.task(event.task);
      if (task === null || task.state !== "pending" || task.owner !== null)
        return refuse("A claim is for a pending task that has no owner.");
      return allow();
    },
  },
});
export default rule;
