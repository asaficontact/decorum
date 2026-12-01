// rules/task.reopen.test.ts: part of the oversize patch of the fake proposer.
import { test } from "node:test";
import { assertNoOpDefault } from "../../../kernel/src/testing.ts";
import rule from "./task.reopen.ts";

test("off is a no-op", () => {
  assertNoOpDefault(rule, []);
});
