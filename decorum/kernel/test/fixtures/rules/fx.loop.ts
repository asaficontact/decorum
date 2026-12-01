// Hook-bus fixture rule (Q-M1-4): a tool.call handler that never returns. The sandbox stops it at HANDLER_TIMEOUT_MS
// (rule error `timeout`) and the trial's wall clock still ends the trial. Used by test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow }) => ({
  key: "fx.loop",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "bool" },
  default: true,
  describe: (value) => (value ? "Fixture fx.loop: loops." : "Fixture fx.loop: off."),
  on: {
    "tool.call": (_event, _state, value) => {
      while (value) {
        // never returns
      }
      return allow();
    },
  },
});
export default rule;
