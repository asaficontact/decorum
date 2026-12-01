// v000-base0 (W1.6). Ports checkAuthorityTool (base_forum enforce.ts) unchanged: under `manager` the authority's own
// `write` and `edit` calls are refused; a `bash` command is not seen. Workers are never refused. Reason verbatim.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "authority",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["manager", "player"] },
  default: "manager",
  describe: {
    manager: "Authority: the authority manages; it may not write or edit files, and workers make every change.",
    player: "Authority: the authority may also write and edit files itself.",
  },
  on: {
    "tool.call": (event, _state, value) => {
      if (value === "manager" && event.actor.role === "manager" && (event.tool === "write" || event.tool === "edit"))
        return refuse("Under this rulebook the authority manages and does not change files itself. Assign the change to a worker (assign_workers, or post the change to an existing worker's thread).");
      return allow();
    },
  },
});
export default rule;
