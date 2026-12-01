// BR-16 (P1 03 section 8.2). Ports checkPost. Scope forum and thread type. `participants`: a post by an agent that
// is neither a participant nor the owner of the thread is refused (the manager included, as checkPost did). Under
// `all` a non-participant's post goes through and then raises `thread.join` with cause `post` (H-12).
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "thread.post",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["all", "participants"] },
  default: "all",
  describe: {
    all: "Posting: anyone may post in these threads.",
    participants: "Posting: a thread takes posts from its participants only.",
  },
  on: {
    "thread.post": (event, state, value) => {
      if (value === "all" || event.thread === null) return allow();
      const me = event.actor.name;
      const thread = state.thread(event.thread.id);
      if (thread !== null && (thread.owner === me || thread.participants.includes(me))) return allow();
      return refuse(`${event.thread.id} takes posts from its participants only. Post in a thread you take part in.`);
    },
  },
});
export default rule;
