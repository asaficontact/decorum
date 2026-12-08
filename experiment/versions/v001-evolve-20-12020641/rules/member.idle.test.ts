// BR-11 member.idle: handler-level tests (kernel/src/testing.ts level 1), every value and hook, and one sandbox load.
import assert from "node:assert/strict";
import { test } from "node:test";
import { assertAllows, assertNoErrors, assertNotifies, callHandler, describeValue, kernel, loadRule, loadRuleFile, makeEvent, valuesOf } from "../../../kernel/src/testing.ts";
import rule from "./member.idle.ts";

const idle = (consecutive: number, last_text = "I think the parser is done.") =>
  makeEvent("member.idle", { actor: kernel(), member: "m2", task: "K3", thread: { id: "T2", type: "work" }, consecutive, last_text });

test("declaration: forum enum quiet | tell_manager, default quiet, detected, member.idle only", () => {
  const r = loadRule(rule);
  assert.equal(r.key, "member.idle");
  assert.deepEqual(r.scope, ["forum"]);
  assert.equal(r.enforcement, "detected");
  assert.equal(r.default, "quiet");
  assert.deepEqual(Object.keys(r.on), ["member.idle"]);
  assert.deepEqual(valuesOf(rule), ["quiet", "tell_manager"]);
  assert.equal(describeValue(rule, "quiet"), "Idle members: the kernel reminds a member whose turn ends with its task open; nobody else is told.");
  assert.equal(describeValue(rule, "tell_manager"), "Idle members: from a member's second idle turn in a row, the manager is told it is not progressing.");
});

test("quiet: nobody is notified, whatever the count", () => {
  for (const n of [1, 2, 3, 10]) assertAllows(callHandler(rule, "member.idle", idle(n), {}, "quiet"));
});

test("tell_manager: nothing on the first idle turn", () => {
  assertAllows(callHandler(rule, "member.idle", idle(1), {}, "tell_manager"));
});

test("tell_manager: from the second consecutive idle turn the manager is notified, with the member's last words", () => {
  const o = callHandler(rule, "member.idle", idle(2), {}, "tell_manager");
  assertNoErrors(o);
  assertNotifies(o, ["manager"], 'm2 is not progressing: 2 turns in a row ended with K3 still in progress. Its last words: "I think the parser is done."');
  assertNotifies(callHandler(rule, "member.idle", idle(3), {}, "tell_manager"), ["manager"], /^m2 is not progressing: 3 turns in a row/);
  assert.equal(callHandler(rule, "member.idle", idle(2), {}, "tell_manager").outcome, "allow");
});

test("tell_manager: long last text is cut to an excerpt; empty last text adds nothing", () => {
  const long = callHandler(rule, "member.idle", idle(2, `  ${"word ".repeat(100)}`), {}, "tell_manager");
  const text = long.notifications[0]!.text;
  assert.match(text, /Its last words: "word word .*\.\.\."$/);
  assert.ok(text.length < 300, `${text.length}`);
  assertNotifies(callHandler(rule, "member.idle", idle(2, "   "), {}, "tell_manager"), ["manager"], "m2 is not progressing: 2 turns in a row ended with K3 still in progress.");
});

test("sandbox: the file loads through the rule sandbox and behaves as natively", () => {
  const s = loadRuleFile(new URL("./member.idle.ts", import.meta.url));
  assert.equal(s.key, "member.idle");
  assert.equal(s.enforcement, "detected");
  assertNotifies(callHandler(s, "member.idle", idle(2), {}, "tell_manager"), ["manager"], /m2 is not progressing/);
  assertAllows(callHandler(s, "member.idle", idle(2), {}, "quiet"));
});
