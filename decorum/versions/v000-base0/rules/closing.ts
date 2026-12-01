// v000-base0 (W1.6). Ports checkFinish (base_forum enforce.ts) unchanged: under `evidence` a worker's finish needs
// evidence of at least 20 characters after trimming. Raised by today's `finish` tool as `task.close`. Since T-4
// the tool no longer marks `evidence` as required; this rule still refuses a finish without it. Reason verbatim.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "closing",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["self", "evidence"] },
  default: "self",
  describe: {
    self: "Closing: a worker finishes its own assignment with a summary.",
    evidence: "Closing: a worker finishes only with evidence: the commands it ran to check the work and what they printed.",
  },
  on: {
    "task.close": (event, _state, value) => {
      if (value === "self") return allow();
      if (event.evidence && event.evidence.trim().length >= 20) return allow();
      return refuse("Under this rulebook you may finish only with evidence: give the commands you ran to check the work and what they printed (at least a line).");
    },
  },
});
export default rule;
