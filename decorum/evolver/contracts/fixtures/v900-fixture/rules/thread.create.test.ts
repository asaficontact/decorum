// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertDefers, assertRefuses, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./thread.create.ts";

const open = makeEvent("thread.create", { actor: member("m1"), type: "work", title: "API shape", goal: "Agree the API.", tasks: [] });

test("manager: a member is refused", () => {
  assertRefuses(callHandler(rule, "thread.create", open, makeState(), "manager"));
});
test("request: a member's thread is deferred to the manager", () => {
  assertDefers(callHandler(rule, "thread.create", open, makeState(), "request"), "manager");
});
test("open: a member opens a thread", () => {
  assertAllows(callHandler(rule, "thread.create", open, makeState(), "open"));
});
