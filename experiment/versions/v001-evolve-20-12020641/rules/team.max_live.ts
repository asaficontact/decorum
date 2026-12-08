// BR-4 (P1 03 section 8.1). Ports checkSpawn (live cap) and checkResume. A member is live while `working` or
// `waiting` (state view section 4). A spawn is refused when the live members plus the members it would start
// exceed the value (all-or-nothing, H-8; from M4 `count` is 1, so: refused when the live count is already the
// value); a resume is refused when the live count is already the value. The kernel retries both later
// (H-8, H-9), so the reason is logged rather than acted on by an agent.
import type { RuleFactory, StateView } from "../../../kernel/src/api.ts";

const live = (state: StateView, except: string | null): number =>
  Object.values(state.members).filter((m) => m.name !== except && (m.state === "working" || m.state === "waiting")).length;
const members = (n: number): string => (n === 1 ? "1 member works" : `${n} members work`);

const rule: RuleFactory<number> = ({ allow, refuse }) => ({
  key: "team.max_live",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 1, max: null },
  default: 4,
  describe: (value) => `Live members: at most ${members(value)} on tasks at the same time; others wait for a free place.`,
  on: {
    "member.spawn": (event, state, value) => {
      const n = live(state, null);
      if (n + event.count <= value) return allow();
      const who = event.members.map((m) => m.name).join(", ") || "the member";
      return refuse(`At most ${members(value)} at the same time and ${n} ${n === 1 ? "is" : "are"} working; ${who} ${event.members.length > 1 ? "start" : "starts"} when a place is free.`);
    },
    "member.resume": (event, state, value) => {
      const n = live(state, event.member);
      if (n < value) return allow();
      return refuse(`At most ${members(value)} at the same time and ${n} ${n === 1 ? "is" : "are"} working; ${event.member} is woken when a place is free.`);
    },
  },
});
export default rule;
