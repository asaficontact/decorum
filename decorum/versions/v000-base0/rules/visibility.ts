// v000-base0 (W1.6). Ports checkRead (base_forum enforce.ts) unchanged: under `participants` an agent reads only
// threads it participates in. The authority owns every thread, so it always may. Reason text is verbatim.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "visibility",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["all", "participants"] },
  default: "all",
  describe: {
    all: "Visibility: you may read every thread.",
    participants: "Visibility: you may read only threads you participate in.",
  },
  on: {
    "thread.read": (event, state, value) => {
      const thread = event.thread === null ? null : state.thread(event.thread.id);
      if (value === "all" || (thread !== null && thread.participants.includes(event.actor.name))) return allow();
      return refuse("Under this rulebook you may read only threads you participate in.");
    },
  },
});
export default rule;
