// BR-7 (P1 03 section 8.1). Raised by the kernel only (actor `kernel`, H-6), before it hands a member the brief of
// an assigned task. `deps_done` refuses while `open_dependencies` (dependencies neither closed nor cancelled; a
// stalled one is open) is not empty; the task stays pending and the kernel raises the hook again later.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "task.start",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["any", "deps_done"] },
  default: "any",
  describe: {
    any: "Starting: a task starts as soon as its owner is free.",
    deps_done: "Starting: a task starts only when every task it depends on is closed or cancelled.",
  },
  on: {
    "task.start": (event, _state, value) => {
      if (value !== "deps_done" || event.open_dependencies.length === 0) return allow();
      return refuse(
        `${event.task ?? "The task"} starts only when every task it depends on is closed or cancelled; still open: ${event.open_dependencies.join(", ")}.`,
      );
    },
  },
});
export default rule;
