// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertNotifies, callHandler, makeEvent, makeState, member } from "../../../kernel/src/testing.ts";
import rule from "./member.idle.ts";

const idle = (consecutive: number) => makeEvent("member.idle", { actor: member("m1"), task: "K1", member: "m1", consecutive, last_text: "Thinking." });

test("quiet: nobody is told", () => {
  assertAllows(callHandler(rule, "member.idle", idle(2), makeState(), "quiet"));
});
test("tell_manager: told from the second idle turn", () => {
  assertAllows(callHandler(rule, "member.idle", idle(1), makeState(), "tell_manager"));
  assertNotifies(callHandler(rule, "member.idle", idle(2), makeState(), "tell_manager"), ["manager"]);
});
