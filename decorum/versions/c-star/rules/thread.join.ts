// BR-14 (P1 03 section 8.2). Thread type only. Joins with cause `assignment` (a task of the thread was given to the
// agent) or `auto` (auto_join at spawn) are always allowed. Cause `self` (`join_thread`) or `post` (posting in a
// thread the agent is not in, H-12): `assigned` refuses; `request` defers a `self` join to the manager (F-14) and
// refuses a `post` join; `open` allows. A refused `post` join refuses the join only, not the post (H-12).
// The manager's own joins are always allowed: it is the approver of requests (F-17 discards a defer on its own
// action) and may read every thread (BR-15).
import type { RuleFactory, ThreadJoinEvent } from "../../../kernel/src/api.ts";

const name = (event: ThreadJoinEvent): string => (event.thread === null ? "this thread" : `${event.thread.id} (${event.thread.type})`);

const rule: RuleFactory = ({ allow, refuse, defer }) => ({
  key: "thread.join",
  scope: ["thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["assigned", "request", "open"] },
  default: "assigned",
  describe: {
    assigned: "Joining: an agent joins a thread of this type only by being assigned one of its tasks.",
    request: "Joining: an agent may ask to join a thread of this type with join_thread; the manager approves or rejects it.",
    open: "Joining: anyone may join a thread of this type.",
  },
  on: {
    "thread.join": (event, state, value) => {
      if (event.cause === "assignment" || event.cause === "auto") return allow();
      if (event.actor.role === "manager" || event.member === state.manager) return allow();
      if (value === "open") return allow();
      if (value === "request") {
        if (event.cause === "self")
          return event.approved !== null ? allow() : defer(state.manager, `${event.member} asks to join ${name(event)}. Let it join?`);
        return refuse(`Posting does not make you a participant of ${name(event)}: ask to join it with join_thread, and the manager approves or rejects it.`);
      }
      return refuse(`An agent joins ${name(event)} only by being assigned one of its tasks. Ask the manager.`);
    },
  },
});
export default rule;
