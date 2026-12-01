// BR-11 (P1 03 section 8.1). Detected, not prevented: `member.idle` is an after hook (H-10), raised when a
// member's turn ended with its task still in progress. The kernel itself nudges the member and stalls the task at
// `member.idle_turns`; this rule can only tell others. `quiet`: nothing. `tell_manager`: from the second
// consecutive idle turn, the manager is notified (subject to the notification caps of F-23 and F-24).
import type { RuleFactory } from "../../../kernel/src/api.ts";

const EXCERPT_MAX = 160;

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
      if (value !== "tell_manager" || event.consecutive < 2) return undefined;
      const said = event.last_text.trim().replace(/\s+/g, " ");
      const excerpt = said.length > EXCERPT_MAX ? `${said.slice(0, EXCERPT_MAX - 3)}...` : said;
      return notify(
        state.manager,
        `${event.member} is not progressing: ${event.consecutive} turns in a row ended with ${event.task ?? "its task"} still in progress.` +
          (excerpt.length > 0 ? ` Its last words: "${excerpt}"` : ""),
      );
    },
  },
});
export default rule;
