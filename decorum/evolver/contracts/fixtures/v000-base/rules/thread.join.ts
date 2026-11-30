// BR-14.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse, defer }) => ({
  key: "thread.join",
  scope: ["thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["assigned", "request", "open"] },
  default: "assigned",
  describe: {
    assigned: "Joining: an agent joins a thread of this type only by being assigned one of its tasks.",
    request: "Joining: an agent may ask to join a thread of this type; the manager approves or rejects it.",
    open: "Joining: anyone may join a thread of this type.",
  },
  on: {
    "thread.join": (event, state, value) => {
      if (event.cause === "assignment" || event.cause === "auto" || event.actor.role === "manager") return allow();
      if (value === "open") return allow();
      if (value === "request" && event.cause === "self" && !event.approved)
        return defer(state.manager, `Let ${event.member} join ${event.thread?.id ?? "the thread"}?`);
      if (value === "request" && event.cause === "self") return allow();
      return refuse("Agents join this thread by being assigned one of its tasks.");
    },
  },
});
export default rule;
