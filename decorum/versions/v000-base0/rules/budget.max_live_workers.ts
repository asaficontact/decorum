// v000-base0 (W1.6). Ports checkSpawn (live cap) and checkResume (base_forum enforce.ts) unchanged. Live workers are
// members `working` or `waiting` (today: workers with a running loop). `member.spawn` is raised once per
// `assign_workers` batch with `count` workers; `member.resume` is probed before a finished worker resumes.
// Both reasons are verbatim.
import type { RuleFactory, StateView } from "../../../kernel/src/api.ts";

const live = (state: StateView): number =>
  Object.values(state.members).filter((m) => m.state === "working" || m.state === "waiting").length;

const rule: RuleFactory<number> = ({ allow, refuse }) => ({
  key: "budget.max_live_workers",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "int", min: 0, max: null },
  default: 4,
  describe: (value) => `Budget: at most ${value} workers at a time.`,
  on: {
    "member.spawn": (event, state, value) => {
      const n = live(state);
      if (n + event.count > value)
        return refuse(`At most ${value} workers may work at once; ${n} are working and you asked for ${event.count} more. Wait for one to finish, or assign fewer.`);
      return allow();
    },
    "member.resume": (_event, state, value) => {
      const n = live(state);
      if (n + 1 > value) return refuse(`At most ${value} workers may work at once; ${n} are working.`);
      return allow();
    },
  },
});
export default rule;
