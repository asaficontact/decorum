// BR-12 (P1 03 section 8.1). `all_tasks_closed`: the manager's end of the trial is refused while any task is
// neither closed nor cancelled (`event.open_tasks`), listing them with their states; the kernel sends the manager
// back with the reason (H-2). `manager`: the manager decides.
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
    "trial.end": (event, state, value) => {
      if (value !== "all_tasks_closed" || event.open_tasks.length === 0) return allow();
      const listed = event.open_tasks.map((id) => {
        const t = state.task(id);
        return t === null ? id : `${id} (${t.state})`;
      });
      return refuse(`The trial ends only when every task is closed or cancelled. Still open: ${listed.join(", ")}. Close or cancel each before ending.`);
    },
  },
});
export default rule;
