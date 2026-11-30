// BR-19.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory<number | null> = ({ allow, refuse }) => ({
  key: "thread.max_members",
  scope: ["thread_type"],
  enforcement: "prevented",
  value: { kind: "int", min: 1, max: null, nullable: true },
  default: null,
  describe: (value) =>
    value === null
      ? "Thread size: a thread of this type takes any number of participants."
      : `Thread size: a thread of this type has no more than ${value} participants besides its owner.`,
  on: {
    "thread.join": (event, state, value) => {
      if (value === null || event.thread === null) return allow();
      const thread = state.thread(event.thread.id);
      if (thread === null || thread.participants.includes(event.member)) return allow();
      const others = thread.participants.filter((p) => p !== thread.owner).length;
      if (others + 1 > value) return refuse(`${thread.id} is full: ${value} participants besides its owner.`);
      return allow();
    },
  },
});
export default rule;
