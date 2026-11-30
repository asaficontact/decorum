// BR-3. Ports checkSpawn (total).
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory<number | null> = ({ allow, refuse }) => ({
  key: "team.max",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 0, max: null, nullable: true },
  default: 6,
  describe: (value) =>
    value === null
      ? "Team size: any number of members may be started."
      : `Team size: no more than ${value} members are started in the trial.`,
  on: {
    "member.spawn": (event, state, value) => {
      if (value === null) return allow();
      const spawned = Object.values(state.members).filter((m) => m.spawned_at !== null).length;
      if (spawned + event.count > value)
        return refuse(`The team is capped at ${value} members and ${spawned} have been started. Give the task to an existing member.`);
      return allow();
    },
    "plan.submit": (event, _state, value) => {
      if (value !== null && event.plan.team.length > value)
        return refuse(`The team is capped at ${value} members; this plan has ${event.plan.team.length}.`);
      return allow();
    },
    "plan.amend": (event, state, value) => {
      if (value !== null && event.change.kind === "add_member" && Object.keys(state.members).length + 1 > value)
        return refuse(`The team is capped at ${value} members and already has ${Object.keys(state.members).length}.`);
      return allow();
    },
  },
});
export default rule;
