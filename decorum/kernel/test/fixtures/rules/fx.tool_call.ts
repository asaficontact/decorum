// Hook-bus fixture rule for `tool.call` (W1.3, W4.13, R-16a, Q-M1-3, Q-M4-13): one per hook, never part of a version.
// Its value picks what the handler returns, whether or not the hook accepts it: allow, refuse, defer (to the
// manager), notify (the manager), route, wrong (an effect `tool.call` does not accept: route), long (a refusal reason
// over RULE_TEXT_MAX_CHARS), throw (the handler throws: rule_error `threw`), state_all (reads every state view field and helper), loop (never returns; Q-M4-21).
// `tool.call` accepts allow, refuse, notify; it discards defer, route (F-11) — allow is never discarded (F-1).
// Used by test/coverage-fixtures.test.ts (handler level), the scripted-trial coverage tests and test/hooks.test.ts.
import type { RuleFactory } from "../../../src/api.ts";

/** Fixtures return effects the hook may not accept on purpose; the kernel must discard those (F-11). */
const out = (effect: unknown): never => effect as never;

const rule: RuleFactory<string> = ({ allow, refuse, defer, notify, route }) => ({
  key: "fx.tool_call",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["allow", "refuse", "notify", "wrong", "long", "defer", "route", "throw", "state_all", "loop"] },
  default: "allow",
  describe: {
    allow: "Fixture fx.tool_call: allow.",
    refuse: "Fixture fx.tool_call: refuse.",
    notify: "Fixture fx.tool_call: notify the manager.",
    wrong: "Fixture fx.tool_call: an effect the hook does not accept.",
    long: "Fixture fx.tool_call: a refusal reason over RULE_TEXT_MAX_CHARS.",
    defer: "Fixture fx.tool_call: defer to the manager.",
    route: "Fixture fx.tool_call: route.",
    throw: "Fixture fx.tool_call: throw.",
    state_all: "Fixture fx.tool_call: read every state view field and helper.",
    loop: "Fixture fx.tool_call: never return (Q-M4-21).",
  },
  on: {
    "tool.call": (event, state, value) => {
      if (value === "refuse") return out(refuse("fx.tool_call refuses " + event.hook + " by " + event.actor.name));
      if (value === "defer") return out(defer(state.manager, "fx.tool_call asks the manager"));
      if (value === "notify") return out(notify(state.manager, "fx.tool_call saw " + event.hook + " by " + event.actor.name));
      if (value === "route") return out(route({ deliver: [], queue: [] }));
      if (value === "wrong") return out(route({ deliver: [], queue: [] }));
      if (value === "long") return out(refuse("x".repeat(600)));
      if (value === "loop") for (;;) {
        // never returns: the sandbox stops it at HANDLER_TIMEOUT_MS (rule_error timeout)
      }
      if (value === "throw") throw new Error("fx.tool_call throws on " + event.hook);
      if (value === "state_all") {
        // S-1 to S-11: every field and helper of the state view, read once (Q-M4-13); a missing one throws
        const firstTask = Object.keys(state.plan.tasks)[0] ?? "K1";
        const firstThread = Object.keys(state.threads)[0] ?? "T1";
        const read = [
          ["clock", typeof state.clock.now === "string" && typeof state.clock.elapsed_sec === "number"],
          ["manager", typeof state.manager === "string"],
          ["limits", "remaining_usd" in state.limits && "remaining_sec" in state.limits],
          ["plan", typeof state.plan.revision === "number" && typeof state.plan.submitted === "boolean"],
          ["members", typeof state.members === "object"],
          ["threads", typeof state.threads === "object"],
          ["usage", typeof state.usage.trial.usd === "number"],
          ["requests", Array.isArray(state.requests)],
          ["decisions", Array.isArray(state.decisions)],
          ["rulebook", typeof state.rulebook.forum === "object"],
          ["posts", Array.isArray(state.posts(firstThread))],
          ["toolCalls", Array.isArray(state.toolCalls(event.actor.name))],
          ["effects", Array.isArray(state.effects("fx.tool_call"))],
          ["task", state.task(firstTask) === null || typeof state.task(firstTask)!.state === "string"],
          ["thread", state.thread(firstThread) === null || typeof state.thread(firstThread)!.type === "string"],
          ["member", state.member(event.actor.name) === null || typeof state.member(event.actor.name)!.state === "string"],
          ["tasksOf", Array.isArray(state.tasksOf(event.actor.name))],
          ["dependentsOf", Array.isArray(state.dependentsOf(firstTask))],
          ["openDependencies", Array.isArray(state.openDependencies(firstTask))],
          ["ownersOfFile", Array.isArray(state.ownersOfFile("README.md"))],
          ["minutesSince", typeof state.minutesSince(state.clock.started_at) === "number"],
        ];
        return notify(state.manager, "fx.tool_call state: " + read.map(([k, ok]) => k + "=" + (ok ? "ok" : "bad")).join(" "));
      }
      return allow();
    },
  },
});
export default rule;
