// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRefuses, callHandler, kernel, makeEvent, makeState } from "../../../kernel/src/testing.ts";
import rule from "./team.max_live.ts";

const busy = makeState({ members: [{ name: "m1", state: "working" }, { name: "m2", state: "waiting" }, { name: "m3", state: "idle" }] });
const spawn = makeEvent("member.spawn", { actor: kernel(), members: [{ name: "m4", role_card: null, persona: null }], count: 1, cause: "task" });
const resume = makeEvent("member.resume", { actor: kernel(), member: "m3", cause: "post" });

test("2: spawn and resume refused with two live members", () => {
  assertRefuses(callHandler(rule, "member.spawn", spawn, busy, 2));
  assertRefuses(callHandler(rule, "member.resume", resume, busy, 2));
});
test("4: spawn and resume allowed", () => {
  assertAllows(callHandler(rule, "member.spawn", spawn, busy, 4));
  assertAllows(callHandler(rule, "member.resume", resume, busy, 4));
});
