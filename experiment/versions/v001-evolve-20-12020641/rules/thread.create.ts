// BR-10 (P1 03 section 8.1). Who opens threads (`open_thread`, or threads in a plan). The manager's (and the
// kernel's) threads are always allowed. `manager`: a member's thread is refused. `request`: a member's thread is
// deferred to the manager (F-14) and allowed on the approved re-raise. `open`: allowed. Scope forum and thread
// type: the value is resolved with the requested type (`event.type`, R-5), so one type can be manager-only.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse, defer }) => ({
  key: "thread.create",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["manager", "request", "open"] },
  default: "manager",
  describe: {
    manager: "Threads: only the manager opens threads; a member's request to open one is refused.",
    request: "Threads: a member may ask to open a thread; the manager approves or rejects it.",
    open: "Threads: anyone may open a thread.",
  },
  on: {
    "thread.create": (event, state, value) => {
      if (event.actor.role !== "member" || value === "open") return allow();
      if (value === "request")
        return event.approved !== null
          ? allow()
          : defer(state.manager, `${event.actor.name} asks to open the ${event.type} thread "${event.title}" (goal: ${event.goal}). Open it?`);
      return refuse(`Only the manager opens ${event.type} threads. Ask the manager in a post.`);
    },
  },
});
export default rule;
