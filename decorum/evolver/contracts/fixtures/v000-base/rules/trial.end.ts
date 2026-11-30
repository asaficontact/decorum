// BR-12.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "trial.end",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["manager", "all_tasks_closed"] },
  default: "manager",
  describe: {
    manager: "Ending: the manager decides when the trial ends.",
    all_tasks_closed: "Ending: the trial ends only when every task is closed or cancelled.",
  },
  on: {
    "trial.end": (event, _state, value) => {
      if (value === "all_tasks_closed" && event.open_tasks.length > 0)
        return refuse(`These tasks are still open: ${event.open_tasks.join(", ")}. Close or cancel each before ending.`);
      return allow();
    },
  },
});
export default rule;
