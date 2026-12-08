import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "plan.acceptance",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["off", "source_excerpt"] },
  default: "off",
  describe: {
    off: "Task instructions have no required format.",
    source_excerpt: "Include the issue's acceptance requirements in each task brief.",
  },
  on: {
    "plan.submit": (event, state, value) => {
      if (value !== "source_excerpt") return allow();
      if (state.effects("plan.acceptance").some(({ hook, effect }) => hook === "plan.submit" && effect === "refuse")) return allow();

      const missing = event.plan.tasks.filter(({ instructions }) => !/^>[ \t]+\S/m.test(instructions));
      if (missing.length === 0) return allow();

      return refuse(
        "Task instructions need issue excerpts for " + missing.map(({ id }) => id).join(", ") +
        ". Resubmit with the relevant acceptance clauses copied verbatim into each listed task's instructions, " +
        "prefixing each quoted line with '> '. Include exact names, argument and result shapes, defaults, " +
        "initial and update behavior, and examples where specified. For checks or review, quote the clauses " +
        "that the owner should verify. Keep the task assignments and add the excerpts alongside your guidance.",
      );
    },
  },
});
export default rule;
