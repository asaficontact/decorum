// BR-10.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse, defer }) => ({
  key: "thread.create",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["manager", "request", "open"] },
  default: "manager",
  describe: {
    manager: "Threads: the manager opens threads; a member's request to open one is refused.",
    request: "Threads: a member may ask to open a thread; the manager approves or rejects it.",
    open: "Threads: anyone may open a thread.",
  },
  on: {
    "thread.create": (event, state, value) => {
      if (event.actor.role !== "member" || value === "open") return allow();
      if (value === "request" && !event.approved) return defer(state.manager, `Open the ${event.type} thread "${event.title}"?`);
      if (value === "manager") return refuse("The manager opens threads. Ask the manager in a post.");
      return allow();
    },
  },
});
export default rule;
