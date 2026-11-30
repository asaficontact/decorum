// BR-4. Ports checkSpawn (live) and checkResume.
import type { RuleFactory, StateView } from "../../../kernel/src/api.ts";

const live = (state: StateView): number =>
  Object.values(state.members).filter((m) => m.state === "working" || m.state === "waiting").length;

const rule: RuleFactory<number> = ({ allow, refuse }) => ({
  key: "team.max_live",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 1, max: null },
  default: 4,
  describe: (value) => `Live members: no more than ${value} members work on tasks at the same time.`,
  on: {
    "member.spawn": (event, state, value) => {
      const n = live(state);
      if (n + event.count > value)
        return refuse(`${value} members may work at once and ${n} are working. Wait for one to finish its task.`);
      return allow();
    },
    "member.resume": (_event, state, value) => {
      const n = live(state);
      if (n >= value) return refuse(`${value} members may work at once and ${n} are working.`);
      return allow();
    },
  },
});
export default rule;
