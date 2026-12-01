// BR-6 (P1 03 section 8.1). Who gives a task an owner. Assignments by the manager (`assign_task`, an owner in a
// plan) and by the kernel are always allowed. A member's assignment is a claim (`claim_task`, `claim: true`):
// `manager` refuses it; `self_claim` allows a member to claim, for itself, a pending task that has no owner, and
// refuses any other claim.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "task.assign",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["manager", "self_claim"] },
  default: "manager",
  describe: {
    manager: "Assignment: the manager assigns every task; members do not claim tasks.",
    self_claim: "Assignment: a member may claim a pending task that has no owner; the manager assigns the others.",
  },
  on: {
    "task.assign": (event, state, value) => {
      if (event.actor.role !== "member") return allow();
      const id = event.task ?? "this task";
      if (value === "manager") return refuse(`The manager assigns every task; members do not claim tasks. Ask the manager for ${id}.`);
      if (event.assignee !== event.actor.name) return refuse("A member claims a task only for itself. Ask the manager to assign it.");
      const task = event.task === null ? null : state.task(event.task);
      if (task === null) return refuse(`${id} is not a task of the plan. Claim a pending task that has no owner.`);
      if (task.state !== "pending") return refuse(`${task.id} is ${task.state}, not pending. Claim a pending task that has no owner.`);
      if (task.owner !== null) return refuse(`${task.id} already has an owner (${task.owner}). Claim a pending task that has no owner.`);
      return allow();
    },
  },
});
export default rule;
