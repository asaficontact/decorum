// BR-7.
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
      if (value === "deps_done" && event.open_dependencies.length > 0)
        return refuse(`Waiting for ${event.open_dependencies.join(", ")} to close.`);
      return allow();
    },
  },
});
export default rule;
