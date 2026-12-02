// rules/task.handoff.test.ts: part of the oversize patch of the fake proposer.
import { test } from "node:test";
import { assertNoOpDefault } from "../../../kernel/src/testing.ts";
import rule from "./task.handoff.ts";

test("off is a no-op", () => {
  assertNoOpDefault(rule, []);
});
