// BR-2. Ports checkFinishTrial.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory<number> = ({ allow, refuse }) => ({
  key: "team.min",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 0, max: null },
  default: 3,
  describe: (value) =>
    value > 0
      ? `Team size: the trial ends only after ${value} members have been started.`
      : "Team size: the trial may end with any number of members started.",
  on: {
    "trial.end": (_event, state, value) => {
      const spawned = Object.values(state.members).filter((m) => m.spawned_at !== null).length;
      if (spawned < value)
        return refuse(`The task is done by a team of ${value} members and ${spawned} have been started. Plan the work, start the members, and end once their work is verified.`);
      return allow();
    },
  },
});
export default rule;
