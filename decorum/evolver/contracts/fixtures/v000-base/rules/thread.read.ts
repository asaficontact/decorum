// BR-15. Ports checkRead.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "thread.read",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["all", "participants"] },
  default: "all",
  describe: {
    all: "Reading: anyone may read these threads.",
    participants: "Reading: a thread is read by its participants and the manager.",
  },
  on: {
    "thread.read": (event, state, value) => {
      if (value === "all" || event.actor.role === "manager" || event.thread === null) return allow();
      const thread = state.thread(event.thread.id);
      if (thread !== null && thread.participants.includes(event.actor.name)) return allow();
      return refuse("This thread is read by its participants. Ask the manager to add you.");
    },
  },
});
export default rule;
