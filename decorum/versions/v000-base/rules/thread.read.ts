// BR-15 (P1 03 section 8.2). Ports checkRead. Scope forum and thread type. `participants`: `read_thread` by an
// agent that is neither a participant nor the owner of the thread is refused; the manager always may read. The
// kernel also probes this hook for routing (F-29: a mention without read permission delivers only a notice) and
// for `list_threads` (F-30: id, type and status only).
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
      if (value === "all" || event.thread === null) return allow();
      const me = event.actor.name;
      if (event.actor.role === "manager" || me === state.manager) return allow();
      const thread = state.thread(event.thread.id);
      if (thread !== null && (thread.owner === me || thread.participants.includes(me))) return allow();
      return refuse(`${event.thread.id} is read by its participants and the manager. Ask the manager to add you.`);
    },
  },
});
export default rule;
