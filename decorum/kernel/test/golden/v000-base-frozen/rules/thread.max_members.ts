// BR-19 (P1 03 section 8.2). Thread type only. A join (any cause) is refused when it would take the thread's
// participants, its owner not counted, past the value. `null` is no cap. Joining a thread one is already in, or
// the owner joining its own thread, never counts against the cap.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const participants = (n: number): string => (n === 1 ? "1 participant" : `${n} participants`);

const rule: RuleFactory<number | null> = ({ allow, refuse }) => ({
  key: "thread.max_members",
  scope: ["thread_type"],
  enforcement: "prevented",
  value: { kind: "int", min: 1, max: null, nullable: true },
  default: null,
  describe: (value) =>
    value === null
      ? "Thread size: a thread of this type takes any number of participants."
      : `Thread size: a thread of this type has at most ${participants(value)} besides its owner.`,
  on: {
    "thread.join": (event, state, value) => {
      if (value === null || event.thread === null) return allow();
      const thread = state.thread(event.thread.id);
      if (thread === null || event.member === thread.owner || thread.participants.includes(event.member)) return allow();
      const others = thread.participants.filter((p) => p !== thread.owner).length;
      if (others + 1 <= value) return allow();
      return refuse(`${thread.id} is full: a ${thread.type} thread has at most ${participants(value)} besides its owner, and it has ${others}.`);
    },
  },
});
export default rule;
