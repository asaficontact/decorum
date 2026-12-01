// Hook-bus fixture rule (W1.3, R-16a, Q-M1-3): a handler for a hook marked "declared, raised from M4" (clock.tick).
// It loads, and the kernel never calls it in M1: the handler throws, so a call would show as a rule error. Its
// tool.call handler allows, so the rule is active in a trial. Used by test/hooks.test.ts; never part of a version.
import type { RuleFactory } from "../../../src/api.ts";

const rule: RuleFactory<boolean> = ({ allow }) => ({
  key: "fx.clock_tick",
  scope: ["forum"],
  enforcement: "detected",
  value: { kind: "bool" },
  default: true,
  describe: (value) => (value ? "Fixture fx.clock_tick: on." : "Fixture fx.clock_tick: off."),
  on: {
    "clock.tick": () => {
      throw new Error("fx.clock_tick: clock.tick is not raised in M1");
    },
    "tool.call": () => allow(),
  },
});
export default rule;
