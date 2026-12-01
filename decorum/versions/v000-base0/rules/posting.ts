// v000-base0 (W1.6). Ports checkPost (base_forum enforce.ts) unchanged: under `participants` an agent posts only
// in threads it participates in. Reason text is verbatim.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "posting",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["all", "participants"] },
  default: "all",
  describe: {
    all: "Posting: you may post in any thread.",
    participants: "Posting: you may post only in threads you participate in.",
  },
  on: {
    "thread.post": (event, state, value) => {
      const thread = event.thread === null ? null : state.thread(event.thread.id);
      if (value === "all" || (thread !== null && thread.participants.includes(event.actor.name))) return allow();
      return refuse("Under this rulebook you may post only in threads you participate in.");
    },
  },
});
export default rule;
