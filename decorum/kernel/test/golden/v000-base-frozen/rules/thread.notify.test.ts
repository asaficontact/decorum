// BR-17 thread.notify: handler-level tests (kernel/src/testing.ts level 1), every value and hook, scope, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertRoutes, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, valuesOf } from "../../../kernel/src/testing.ts";
import type { RoutedMessage, Routing } from "../../../kernel/src/api.ts";
import rule from "./thread.notify.ts";

const T1 = { id: "T1", type: "general" };
// The default routing of a post by m1 in T1 (participants manager, m1..m4): m3 and m4 are idle and queued (F-25).
const DEFAULT: Routing = { deliver: ["manager", "m2"], queue: ["m3", "m4"] };
const postMessage = (mentions: string[], author = "m1"): RoutedMessage => ({
  kind: "post",
  seq: 9,
  thread: "T1",
  post: { id: "P3", author, at: "2026-12-02T12:00:00.000Z", kind: "note", mentions, chars: 12 },
});
const route = (message: RoutedMessage, routing: Routing = DEFAULT) => makeEvent("message.route", { actor: kernel(), thread: T1, message, routing });

test("declaration: thread type only, enum all | mentions | digest, default all, prevented, message.route only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "thread.notify");
  assert.deepEqual(r.scope, ["thread_type"]);
  assert.equal(r.enforcement, "prevented");
  assert.equal(r.default, "all");
  assert.deepEqual(Object.keys(r.on), ["message.route"]);
  assert.deepEqual(valuesOf(rule), ["all", "mentions", "digest"]);
  assert.equal(describeValue(rule, "all"), "Notices: a post in a thread of this type reaches every participant, as the kernel routes it by default.");
  assert.equal(describeValue(rule, "mentions"), "Notices: a post in a thread of this type reaches only the agents it mentions; @all mentions every participant.");
  assert.equal(describeValue(rule, "digest"), "Notices: a post in a thread of this type wakes the agents it mentions; the other participants read it at their next turn.");
});

test("all: the routing so far is kept (no route effect)", () => {
  const o = callHandler(rule, "message.route", route(postMessage(["m3"])), {}, "all");
  assert.equal(o.called, true);
  assertAllows(o);
});

test("mentions: only the mentioned recipients are delivered, nobody is queued", () => {
  assertRoutes(callHandler(rule, "message.route", route(postMessage(["m3"])), {}, "mentions"), { deliver: ["m3"], queue: [] });
  assertRoutes(callHandler(rule, "message.route", route(postMessage([])), {}, "mentions"), { deliver: [], queue: [] });
  assertRoutes(callHandler(rule, "message.route", route(postMessage(["m2", "m4"])), {}, "mentions"), { deliver: ["m2", "m4"], queue: [] });
});

test("mentions: @all delivers to every recipient; the author is never a recipient", () => {
  assertRoutes(callHandler(rule, "message.route", route(postMessage(["all"])), {}, "mentions"), { deliver: ["manager", "m2", "m3", "m4"], queue: [] });
  assertRoutes(callHandler(rule, "message.route", route(postMessage(["all"]), { deliver: ["m1", "m2"], queue: ["m3"] }), {}, "mentions"), { deliver: ["m2", "m3"], queue: [] });
});

test("mentions: an agent not in the routing so far is not added (F-27: the routing produced so far is the input)", () => {
  assertRoutes(callHandler(rule, "message.route", route(postMessage(["m3", "m9"])), {}, "mentions"), { deliver: ["m3"], queue: [] });
});

test("digest: the mentioned recipients are delivered, the others queued", () => {
  assertRoutes(callHandler(rule, "message.route", route(postMessage(["m3"])), {}, "digest"), { deliver: ["m3"], queue: ["manager", "m2", "m4"] });
  assertRoutes(callHandler(rule, "message.route", route(postMessage([])), {}, "digest"), { deliver: [], queue: ["manager", "m2", "m3", "m4"] });
  assertRoutes(callHandler(rule, "message.route", route(postMessage(["all"])), {}, "digest"), { deliver: ["manager", "m2", "m3", "m4"], queue: [] });
});

test("mentions and digest: a routing that would not change gives no route effect", () => {
  assertAllows(callHandler(rule, "message.route", route(postMessage(["m2"]), { deliver: ["m2"], queue: [] }), {}, "mentions"));
  assertAllows(callHandler(rule, "message.route", route(postMessage(["m2"]), { deliver: ["m2"], queue: ["m3"] }), {}, "digest"));
});

test("mentions and digest: messages other than posts keep their routing", () => {
  const closed: RoutedMessage = { kind: "task_closed", seq: 12, task: "K1", thread: "T1", by: "m1" };
  const tclosed: RoutedMessage = { kind: "thread_closed", seq: 13, thread: "T1", by: "manager" };
  for (const value of ["mentions", "digest"]) {
    assertAllows(callHandler(rule, "message.route", route(closed, { deliver: ["manager"], queue: [] }), {}, value));
    assertAllows(callHandler(rule, "message.route", route(tclosed, { deliver: ["m1", "m2"], queue: [] }), {}, value));
  }
});

test("scope: thread type only, so the rule is not called for an event with no thread (R-8a)", () => {
  const o = callHandler(rule, "message.route", makeEvent("message.route", { actor: kernel(), thread: null, message: postMessage(["m3"]), routing: DEFAULT }), {}, "mentions");
  assert.equal(o.called, false);
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./thread.notify.ts", import.meta.url));
  assert.equal(s.key, "thread.notify");
  assertRoutes(callHandler(s, "message.route", route(postMessage(["m3"])), {}, "mentions"), { deliver: ["m3"], queue: [] });
  assertRoutes(callHandler(s, "message.route", route(postMessage(["m3"])), {}, "digest"), { deliver: ["m3"], queue: ["manager", "m2", "m4"] });
  assertAllows(callHandler(s, "message.route", route(postMessage(["m3"])), {}, "all"));
});
