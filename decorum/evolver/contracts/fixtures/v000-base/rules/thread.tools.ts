// BR-18. Prevents write and edit; a bash command is not seen.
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
      if (value === "no_edit" && event.actor.role === "member" && event.mutating)
        return refuse(`Tasks in ${event.thread?.type ?? "this"} threads do not change files. Report the change you want instead.`);
      return allow();
    },
  },
});
export default rule;
