// BR-1 (P1 03 section 8.1). Ports checkAuthorityTool. Under `false` the manager's `write` and `edit` calls are
// refused (prevented); a `bash` command that writes files is not seen by `tool.call` (H-17), so it is not prevented.
// Members are never refused by this rule.
import type { RuleFactory, ToolCallEvent } from "../../../kernel/src/api.ts";

const isEdit = (event: ToolCallEvent): boolean => event.tool === "write" || event.tool === "edit";

const rule: RuleFactory<boolean> = ({ allow, refuse }) => ({
  key: "manager.edits",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "bool" },
  default: false,
  describe: (value) =>
    value
      ? "Editing: the manager may write and edit files itself."
      : "Editing: the manager does not write or edit files; it assigns every change to a member.",
  on: {
    "tool.call": (event, _state, value) => {
      if (value || event.actor.role !== "manager" || !isEdit(event)) return allow();
      return refuse("The manager does not write or edit files. Assign the change to a member.");
    },
  },
});
export default rule;
