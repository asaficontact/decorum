// BR-3 (P1 03 section 8.1). Ports checkSpawn (total cap). `null` is no cap. Three hooks:
// - member.spawn: refuse a spawn that would take the number of members started (spawned_at set) past the value;
// - plan.submit: refuse a plan whose team has more entries than the value;
// - plan.amend: refuse an `add_member` change that would take the team (every entry, started or not) past it.
import type { RuleFactory, StateView } from "../../../kernel/src/api.ts";

const started = (state: StateView): number => Object.values(state.members).filter((m) => m.spawned_at !== null).length;
const members = (n: number): string => (n === 1 ? "1 member" : `${n} members`);

const rule: RuleFactory<number | null> = ({ allow, refuse }) => ({
  key: "team.max",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 0, max: null, nullable: true },
  default: 6,
  describe: (value) =>
    value === null
      ? "Team size: the team may have any number of members."
      : `Team size: the team has at most ${members(value)}; a larger plan, team addition or start is refused.`,
  on: {
    "member.spawn": (event, state, value) => {
      if (value === null) return allow();
      const n = started(state);
      if (n + event.count <= value) return allow();
      return refuse(
        `The team has at most ${members(value)} and ${n} ${n === 1 ? "has" : "have"} been started. ` +
          "Give the task to a member who has already been started.",
      );
    },
    "plan.submit": (event, _state, value) => {
      if (value === null || event.plan.team.length <= value) return allow();
      return refuse(`The team has at most ${members(value)}; this plan has ${event.plan.team.length}. Plan for a smaller team.`);
    },
    "plan.amend": (event, state, value) => {
      if (value === null || event.change.kind !== "add_member") return allow();
      const team = Object.keys(state.members);
      if (team.includes(event.change.member.name) || team.length + 1 <= value) return allow();
      return refuse(`The team has at most ${members(value)} and already has ${team.length}. Give the work to an existing member.`);
    },
  },
});
export default rule;
