// BR-11. Detects: the member's turn has already ended; the rule can only tell the manager.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ notify }) => ({
  key: "member.idle",
  scope: ["forum"],
  enforcement: "detected",
  value: { kind: "enum", values: ["quiet", "tell_manager"] },
  default: "quiet",
  describe: {
    quiet: "Idle members: the kernel reminds a member whose turn ends with its task open; nobody else is told.",
    tell_manager: "Idle members: from a member's second idle turn in a row, the manager is told it is not progressing.",
  },
  on: {
    "member.idle": (event, state, value) => {
      if (value === "tell_manager" && event.consecutive >= 2)
        return notify(state.manager, `${event.member} ended ${event.consecutive} turns in a row without progress on ${event.task ?? "its task"}.`);
      return undefined;
    },
  },
});
export default rule;
