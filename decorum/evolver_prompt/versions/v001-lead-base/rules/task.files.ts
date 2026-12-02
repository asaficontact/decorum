// BR-9 (P1 03 section 8.1). `owned`: a member's `write` or `edit` is refused when any of its paths is outside the
// `files` globs of the member's current task, if that task lists files (prevented). A `bash` command is not seen
// by `tool.call` (its `paths` are empty, H-17), so shell edits are not prevented. Glob syntax as the state view's
// `ownersOfFile` (kernel/src/state.ts globMatches): `*` within one path segment, `?` one character other than
// `/`, `**` any number of segments.
import type { RuleFactory, StateView } from "../../../kernel/src/api.ts";

const globMatches = (glob: string, path: string): boolean => {
  let re = "^";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i] as string;
    if (c === "*") {
      if (glob[i + 1] === "*") {
        i++;
        if (glob[i + 1] === "/") {
          i++;
          re += "(?:.*/)?";
        } else re += ".*";
      } else re += "[^/]*";
    } else if (c === "?") re += "[^/]";
    else re += c.replace(/[.+^${}()|[\]\\]/g, "\\$&");
  }
  return new RegExp(re + "$").test(path);
};

const othersOwning = (state: StateView, paths: readonly string[], me: string): string[] => {
  const out: string[] = [];
  for (const p of paths) for (const o of state.ownersOfFile(p)) if (o !== me && !out.includes(o)) out.push(o);
  return out;
};

const rule: RuleFactory = ({ allow, refuse }) => ({
  key: "task.files",
  scope: ["forum"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["none", "owned"] },
  default: "none",
  describe: {
    none: "Files: a member may write and edit any file.",
    owned: "Files: a member writes and edits only the files its current task lists, when the task lists files.",
  },
  on: {
    "tool.call": (event, state, value) => {
      if (value !== "owned" || event.actor.role !== "member" || (event.tool !== "write" && event.tool !== "edit")) return allow();
      const me = event.actor.name;
      const current = state.member(me)?.current_task ?? event.task;
      const task = current === null ? null : state.task(current);
      if (task === null || task.files.length === 0) return allow();
      const outside = event.paths.filter((p) => !task.files.some((g) => globMatches(g, p)));
      if (outside.length === 0) return allow();
      const owners = othersOwning(state, outside, me);
      const ask = owners.length > 0 ? `Ask ${owners.join(" or ")}, whose task lists it, or the manager.` : "Ask the manager to add it to your task.";
      return refuse(`A member writes and edits only the files its current task lists. ${outside.join(", ")} is outside ${task.id} (${task.files.join(", ")}). ${ask}`);
    },
  },
});
export default rule;
