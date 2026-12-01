// BR-5 (P1 03 section 8.1). Who may change the plan (`amend_plan`, `reopen_task`, `propose_task`; H-4 raises it
// once per change). The manager's own changes (and any change the kernel makes) are always allowed.
// `manager`: a member's change is refused. `propose`: a member's change is deferred to the manager (F-14); on the
// approved re-raise (F-19) it is allowed. `any`: allowed.
import type { PlanChange, RuleFactory } from "../../../kernel/src/api.ts";

const question = (who: string, change: PlanChange): string => {
  switch (change.kind) {
    case "add_task":
      return `${who} proposes a new task "${change.task.title}". Add it to the plan?`;
    case "update_task":
      return `${who} proposes to change ${change.task} (${Object.keys(change.fields).join(", ") || "no field"}). Accept the change?`;
    case "cancel_task":
      return `${who} proposes to cancel ${change.task} (reason: ${change.reason}). Cancel it?`;
    case "reopen_task":
      return `${who} proposes to reopen ${change.task} (reason: ${change.reason}). Reopen it?`;
    case "add_member":
      return `${who} proposes to add the member ${change.member.name} to the team. Add it?`;
  }
};

const rule: RuleFactory = ({ allow, refuse, defer }) => ({
  key: "plan.amend",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["manager", "propose", "any"] },
  default: "manager",
  describe: {
    manager: "Plan changes: only the manager changes the plan; a member's change is refused.",
    propose: "Plan changes: a member's change to the plan is sent to the manager, who approves or rejects it.",
    any: "Plan changes: anyone may change the plan.",
  },
  on: {
    "plan.amend": (event, state, value) => {
      if (event.actor.role !== "member" || value === "any") return allow();
      if (value === "propose") return event.approved !== null ? allow() : defer(state.manager, question(event.actor.name, event.change));
      return refuse("Only the manager changes the plan. Ask the manager in a post.");
    },
  },
});
export default rule;
