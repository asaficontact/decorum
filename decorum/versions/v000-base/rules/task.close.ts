// BR-8: the rule of P1 03 section 5.1, with its texts. In every value, a member that does not own the task cannot
// close it. `evidence`: a close needs evidence of at least 20 characters after trimming (ports checkFinish; the
// tool schema keeps `evidence` optional, T-4, and this rule refuses instead). `manager`: an owner's close is
// deferred to the manager (the task is `close_pending` meanwhile, F-22) and allowed on the approved re-raise.
// Scope forum and thread type: a thread type may set its own value for the tasks of its threads (R-5).
import type { RuleFactory } from "../../../kernel/src/api.ts"; // type-only import, erased at run time

const rule: RuleFactory = ({ allow, refuse, defer }) => ({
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
