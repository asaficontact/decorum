// BR-18 (P1 03 section 8.2). Thread type only. For `tool.call` the event's thread is the thread of the actor's
// current task (R-6), so the value is that thread type's. `no_edit`: a member's `write` and `edit` are refused
// while its current task's thread has this type (prevented). A `bash` command is not seen by `tool.call` (H-17).
// The manager has no current-task thread (R-6) and is never refused by this rule.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "thread.tools",
  scope: ["thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["inherit", "no_edit"] },
  default: "inherit",
  describe: {
    inherit: "Tools: a member working on a task of this thread type uses every tool its role allows.",
    no_edit: "Tools: a member working on a task of this thread type does not write or edit files.",
  },
  on: {
    "tool.call": (event, _state, value) => {
      if (value !== "no_edit" || event.actor.role !== "member" || (event.tool !== "write" && event.tool !== "edit")) return allow();
      const where = event.thread === null ? "this type of thread" : `a ${event.thread.type} thread (${event.thread.id})`;
      return refuse(`A member working on a task of ${where} does not write or edit files. Report the change you want in the thread instead.`);
    },
  },
});
export default rule;
