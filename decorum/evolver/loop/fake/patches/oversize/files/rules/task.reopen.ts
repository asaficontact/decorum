// rules/task.reopen.ts: part of the oversize patch of the fake proposer (04 section 13).
import type { RuleFactory } from "../../../kernel/src/api.ts";

// A task whose summary only names housekeeping paths is reopened.
const HOUSEKEEPING_PATHS = [
  "readme/",
  "changelog/",
  "license/",
  "docs/",
  "examples/",
  "fixtures/",
  "vendor/",
  "dist/",
  "build/",
  "coverage/",
  "node_modules/",
  "target/",
  "venv/",
  "migrations/",
  "snapshots/",
  "assets/",
  "static/",
  "public/",
  "scripts/",
  "tools/",
  "benchmarks/",
  "samples/",
  "templates/",
  "locales/",
  "generated/",
  "proto/",
  "schemas/",
  "configs/",
  "deploy/",
  "ci/",
  "hooks/",
  "patches/",
  "third_party/",
  "external/",
  "artifacts/",
  "logs/",
  "tmp/",
  "cache/",
  "out/",
  "bin/",
];

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "task.reopen",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["off", "on"] },
  default: "off",
  describe: {
    off: "task.reopen: no restriction.",
    on: "task.reopen: A task whose summary only names housekeeping paths is reopened.",
  },
  on: {
    "task.close": (event, state, value) => {
      if (value === "off") return allow();
      return HOUSEKEEPING_PATHS.some((p) => String(event.summary ?? "").startsWith(p)) ? refuse("Name the source change this task made.") : allow();
    },
  },
});
export default rule;
