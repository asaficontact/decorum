// BR-16. Ports checkPost.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "thread.post",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["all", "participants"] },
  default: "all",
  describe: {
    all: "Posting: anyone may post in these threads.",
    participants: "Posting: a thread takes posts from its participants.",
  },
  on: {
    "thread.post": (event, state, value) => {
      if (value === "all" || event.thread === null) return allow();
      const thread = state.thread(event.thread.id);
      if (thread !== null && thread.participants.includes(event.actor.name)) return allow();
      return refuse("This thread takes posts from its participants. Post in a thread you take part in.");
    },
  },
});
export default rule;
