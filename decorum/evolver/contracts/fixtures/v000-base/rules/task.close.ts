// BR-8. The rule of P1 03 section 5.1. In every value, a member that does not own the task cannot close it.
import type { RuleFactory } from "../../../kernel/src/api.ts";   // type-only import, erased at run time

const rule: RuleFactory = ({ allow, refuse, defer, notify }) => ({
  key: "task.close",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["self", "evidence", "manager"] },
  default: "self",
  describe: {
    self: "Closing: an owner closes its own task with a summary.",
    evidence: "Closing: a task closes only with evidence: the commands run to check the work and what they printed.",
    manager: "Closing: only the manager closes a task; an owner's close is sent to the manager for approval.",
  },
  on: {
    "task.close": (event, state, value) => {
      if (event.actor.role === "member" && event.actor.name !== event.owner)
        return refuse("Only the task's owner or the manager can close it.");
      if (value === "evidence" && (event.evidence ?? "").trim().length < 20)
        return refuse("Give the commands you ran to check the work and what they printed (at least a line).");
      if (value === "manager" && event.actor.role !== "manager" && !event.approved)
        return defer(state.manager, `Close ${event.task}?`);
      return allow();
    },
  },
});
export default rule;
