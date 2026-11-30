// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertDefers, assertRefuses, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./thread.join.ts";
import type { JoinCause } from "../../../kernel/src/api.ts";

const join = (cause: JoinCause) => makeEvent("thread.join", { actor: member("m2"), thread: { id: "T2", type: "work" }, member: "m2", cause });

test("every value: assignment and auto joins are allowed", () => {
  for (const value of ["assigned", "request", "open"]) {
    assertAllows(callHandler(rule, "thread.join", join("assignment"), makeState(), value));
    assertAllows(callHandler(rule, "thread.join", join("auto"), makeState(), value));
  }
});
test("assigned: self and post joins are refused", () => {
  assertRefuses(callHandler(rule, "thread.join", join("self"), makeState(), "assigned"));
  assertRefuses(callHandler(rule, "thread.join", join("post"), makeState(), "assigned"));
});
test("request: a self join is deferred, a post join refused", () => {
  assertDefers(callHandler(rule, "thread.join", join("self"), makeState(), "request"), "manager");
  assertRefuses(callHandler(rule, "thread.join", join("post"), makeState(), "request"));
});
test("open: allowed", () => {
  assertAllows(callHandler(rule, "thread.join", join("self"), makeState(), "open"));
});
