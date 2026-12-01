// v000-base0 (W1.6). Ports checkSpawn (total cap) (base_forum enforce.ts) unchanged. Total = every member in the
// state view, unspawned included (today: workers assigned so far). null = no cap. Reason verbatim.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory<number | null> = ({ allow, refuse }) => ({
  key: "budget.max_workers_total",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 0, max: null, nullable: true },
  default: 6,
  describe: (value) =>
    value === null
      ? "Budget: any number of workers may be started in the trial."
      : `Budget: at most ${value} workers in the trial.`,
  on: {
    "member.spawn": (event, state, value) => {
      if (value === null) return allow();
      const total = Object.keys(state.members).length;
      if (total + event.count > value)
        return refuse(`At most ${value} workers may be started in this trial; ${total} have been. Reuse a worker by posting to its thread.`);
      return allow();
    },
  },
});
export default rule;
