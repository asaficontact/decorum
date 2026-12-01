// rules/task.scope.ts: part of the oversize patch of the fake proposer (04 section 13).
import type { RuleFactory } from "../../../kernel/src/api.ts";

// A task touching only generated or vendored paths is not closed.
const IGNORED_PATHS = [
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
  key: "task.scope",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["off", "on"] },
  default: "off",
  describe: {
    off: "task.scope: no restriction.",
    on: "task.scope: A task touching only generated or vendored paths is not closed.",
  },
  on: {
    "task.close": (event, state, value) => {
      if (value === "off") return allow();
      return IGNORED_PATHS.some((p) => String(event.summary ?? "").includes(p)) ? refuse("Change source files, not generated or vendored ones.") : allow();
    },
  },
});
export default rule;
