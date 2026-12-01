// BR-13 (P1 03 section 8.1; P1 04 C-5). `enforce`: a member whose role card sets `tools: no_edit` has its `write`
// and `edit` calls refused (prevented). A `bash` command is not seen by `tool.call` (H-17), so it is not prevented.
// `ignore`: role cards are advice only.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "role.tools",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["enforce", "ignore"] },
  default: "enforce",
  describe: {
    enforce: "Roles: a member whose role card says tools: no_edit does not write or edit files.",
    ignore: "Roles: role cards are advice only; any member may write and edit files.",
  },
  on: {
    "tool.call": (event, state, value) => {
      if (value !== "enforce" || event.actor.role !== "member" || (event.tool !== "write" && event.tool !== "edit")) return allow();
      const card = state.member(event.actor.name)?.role_card ?? null;
      if (card === null || card.tools !== "no_edit") return allow();
      return refuse(
        `Your role card (${card.name}) says tools: no_edit, so you do not write or edit files. Tell the task's owner or the manager what to change.`,
      );
    },
  },
});
export default rule;
