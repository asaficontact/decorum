import assert from "node:assert/strict";
import { test } from "node:test";
import type { PlannedTask } from "../../../kernel/src/api.ts";
import {
  assertAllows, assertRefuses, call, callHandler, makeEvent, runScriptedTrial, say,
} from "../../../kernel/src/testing.ts";
import rule from "./plan.acceptance.ts";

function submission(...instructions: string[]) {
  const tasks: PlannedTask[] = instructions.map((brief, index) => ({
    id: "K" + (index + 1), title: "Work", goal: "Update behavior", instructions: brief,
    owner: null, collaborators: [], depends_on: [], files: [], labels: [],
  }));
  return makeEvent("plan.submit", { task: null, thread: null, plan: { tasks, team: [], threads: [] } });
}

test("the disabled rule permits prose-only briefs and the enabled rule permits quoted clauses", () => {
  const prose = submission("Update the behavior.");
  assertAllows(callHandler(rule, "plan.submit", prose, {}, "off"));
  assertAllows(callHandler(rule, "plan.submit", submission("Details follow.\n> Keep the original ordering."), {}, "source_excerpt"));
  assertAllows(callHandler(rule, "plan.submit", submission(), {}, "source_excerpt"));
});

test("the refusal identifies incomplete briefs and permits an unchanged retry", () => {
  const event = submission("> Keep the original ordering.", "   >  ");
  const first = callHandler(rule, "plan.submit", event, {}, "source_excerpt");
  assertRefuses(first);
  assert.match(first.reason ?? "", /for K2\./);
  assertAllows(callHandler(rule, "plan.submit", event, {
    effects: { "plan.acceptance": [{
      seq: 1, at: "2026-01-01T00:00:00.000Z", hook: "plan.submit", effect: "refuse",
      recipients: ["manager"], task: null, thread: null,
    }] },
  }, "source_excerpt"));
});

function submit(instructions: string) {
  return call("submit_plan", {
    tasks: [{ title: "Update sorting", goal: "Preserve tie order", instructions, owner: "worker" }],
    team: [{ name: "worker" }],
    threads: [],
  });
}

for (const revisedBrief of ["> Keep the original ordering for ties.", "Update sorting."]) {
  test("submission feedback precedes dispatch; retry with " + (revisedBrief.startsWith(">") ? "an excerpt" : "unchanged prose"), async () => {
    let submissions = 0;
    const trial = await runScriptedTrial({
      versionDir: new URL("..", import.meta.url),
      set: { "forum.team.min": 0 },
      members: {
        worker: (turn) => turn.made.some(({ tool }) => tool === "close_task")
          ? say("Finished.")
          : call("close_task", { task: "K1", summary: "Sorting checked.", evidence: "Checked tie order." }),
      },
      manager: (turn) => {
        if (submissions === 0) {
          submissions++;
          return submit("Update sorting.");
        }
        if (submissions === 1 && turn.lastResults.some((result) => result.tool === "submit_plan" && result.isError)) {
          submissions++;
          return submit(revisedBrief);
        }
        return say("Work submitted.");
      },
    });
    const decisions = trial.decisions({ rule: "plan.acceptance", hook: "plan.submit", effect: "refuse" });
    assert.equal(decisions.length, 1);
    const [accepted] = trial.eventsOf("plan_submitted");
    assert.ok(accepted && decisions[0]!.seq < accepted.seq);
    const [started] = trial.eventsOf("task_started");
    assert.ok(started && accepted.seq < started.seq);
    assert.equal(trial.eventsOf("task_closed").length, 1);
    assert.deepEqual(trial.ruleErrors(), []);
    assert.equal(trial.summary.end_reason, "manager_done");
  });
}
