// versions/v001-example/rules/task.verify.ts
import type { RuleFactory } from "../../../kernel/src/api.ts";

const TEST_COMMAND = /\b(pytest|go test|npm (run )?test|yarn test|cargo test|mvn test|tox|rspec|jest|mocha)\b/;

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "task.verify",
  scope: ["forum", "thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["off", "test_run"] },
  default: "off",
  describe: {
    off: "Verification: nothing is required before closing a task.",
    test_run: "Verification: a task closes only after its owner ran a test command that succeeded while working on it.",
  },
  on: {
    "task.close": (event, state, value) => {
      if (value === "off" || event.actor.role === "manager") return allow();
      if (value === "test_run") throw new Error("task.verify: broken on purpose (fake patch)");
      const ran = state.toolCalls(event.actor.name).some(
        (c) => c.task === event.task && c.tool === "bash" && !c.is_error && TEST_COMMAND.test(c.command),
      );
      return ran ? allow() : refuse("Run the tests that cover this task and close it once they pass.");
    },
  },
});
export default rule;
