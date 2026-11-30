// BR-13. Prevents write and edit by a no_edit member; a bash command is not seen.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "role.tools",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["enforce", "ignore"] },
  default: "enforce",
  describe: {
    enforce: "Roles: a member whose role card says no_edit does not write or edit files.",
    ignore: "Roles: role cards are advice; any member may write and edit files.",
  },
  on: {
    "tool.call": (event, state, value) => {
      if (value !== "enforce" || event.actor.role !== "member" || !event.mutating) return allow();
      if (state.member(event.actor.name)?.role_card?.tools === "no_edit")
        return refuse("Your role card is no_edit. Report the change you want to the task's owner or the manager.");
      return allow();
    },
  },
});
export default rule;
