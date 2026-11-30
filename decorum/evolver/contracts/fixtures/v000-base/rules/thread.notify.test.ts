// Fixture test (v900-fixture): type-checks at MC; runs once the kernel implements testing.ts (W1.4, W4.18).
import { test } from "node:test";
import { assertAllows, assertRoutes, callHandler, kernel, makeEvent, makeState } from "../../../kernel/src/testing.ts";
import rule from "./thread.notify.ts";

const state = makeState({ threads: [{ id: "T1", type: "general", owner: "manager", participants: ["manager", "m1", "m2", "m3"] }] });
const route = (mentions: string[]) =>
  makeEvent("message.route", {
    actor: kernel(),
    thread: { id: "T1", type: "general" },
    message: { kind: "post", seq: 9, thread: "T1", post: { id: "P3", author: "m1", at: "2026-12-02T12:00:00Z", kind: "note", mentions, chars: 12 } },
    routing: { deliver: ["manager", "m2"], queue: ["m3"] },
  });

test("all: the default routing is kept", () => {
  assertAllows(callHandler(rule, "message.route", route(["m2"]), state, "all"));
});
test("mentions: only mentioned agents; @all is every participant", () => {
  assertRoutes(callHandler(rule, "message.route", route(["m2"]), state, "mentions"), { deliver: ["m2"], queue: [] });
  assertRoutes(callHandler(rule, "message.route", route(["all"]), state, "mentions"), { deliver: ["manager", "m2", "m3"], queue: [] });
});
test("digest: mentioned delivered, other participants queued", () => {
  assertRoutes(callHandler(rule, "message.route", route(["m2"]), state, "digest"), { deliver: ["m2"], queue: ["manager", "m3"] });
});
