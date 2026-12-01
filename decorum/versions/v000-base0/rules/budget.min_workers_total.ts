// v000-base0 (W1.6). Ports checkFinishTrial (base_forum enforce.ts) unchanged: the authority may not end the trial
// before it has started the value's number of workers. Total = every member in the state view (today: workers
// assigned so far). Reason verbatim; the kernel re-prompts it as `[rulebook] <reason>`.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory<number> = ({ allow, refuse }) => ({
  key: "budget.min_workers_total",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 0, max: null },
  default: 3,
  describe: (value) =>
    value > 0
      ? `Budget: at least ${value} workers in the trial.`
      : "Budget: the authority may finish with any number of workers started.",
  on: {
    "trial.end": (_event, state, value) => {
      const total = Object.keys(state.members).length;
      if (total >= value) return allow();
      return refuse(`Under this rulebook the task is done by a team of at least ${value} workers, and you have started ${total}. Design the team, open threads, assign the workers, and finish only when their work is verified.`);
    },
  },
});
export default rule;
