// BR-1. Ports checkAuthorityTool. Prevents the manager's write and edit; a bash command is not seen.
import type { RuleFactory } from "../../../kernel/src/api.ts";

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
      if (!value && event.actor.role === "manager" && (event.tool === "write" || event.tool === "edit"))
        return refuse("The manager does not change files itself. Assign the change to a member.");
      return allow();
    },
  },
});
export default rule;
