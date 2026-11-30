// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./thread.post.ts";

const state = makeState({ threads: [{ id: "T2", type: "work", owner: "manager", participants: ["manager", "m1"] }] });
const post = (actor = member("m2")) => makeEvent("thread.post", { actor, thread: { id: "T2", type: "work" }, text: "Hello.", mentions: [], kind: "note" });

test("all: a non-participant posts", () => {
  assertAllows(callHandler(rule, "thread.post", post(), state, "all"));
});
test("participants: a non-participant is refused, a participant posts", () => {
  assertRefuses(callHandler(rule, "thread.post", post(), state, "participants"));
  assertAllows(callHandler(rule, "thread.post", post(member("m1")), state, "participants"));
});
