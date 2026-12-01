// BR-2 (P1 03 section 8.1). Ports checkFinishTrial. `trial.end` is refused while fewer than the value of members
// have been started (spawned at least once: `spawned_at` is set; a member stopped since still counts).
import type { RuleFactory, StateView } from "../../../kernel/src/api.ts";

const started = (state: StateView): number => Object.values(state.members).filter((m) => m.spawned_at !== null).length;
const members = (n: number): string => (n === 1 ? "1 member" : `${n} members`);

const rule: RuleFactory<number> = ({ allow, refuse }) => ({
  key: "team.min",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 0, max: null },
  default: 3,
  describe: (value) =>
    value > 0
      ? `Team size: the trial ends only after at least ${members(value)} ${value === 1 ? "has" : "have"} been started.`
      : "Team size: the trial may end with any number of members started.",
  on: {
    "trial.end": (_event, state, value) => {
      const n = started(state);
      if (n >= value) return allow();
      return refuse(
        `The trial ends only after at least ${members(value)} ${value === 1 ? "has" : "have"} been started, and ${n} ${n === 1 ? "has" : "have"} been. ` +
          `Plan the work for a team of ${value}, start the members, and end once their work is verified.`,
      );
    },
  },
});
export default rule;
