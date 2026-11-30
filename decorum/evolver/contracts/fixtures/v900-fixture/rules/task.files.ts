// BR-9. Prevents write and edit outside the task's files; a bash command is not seen.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const globToRegExp = (glob: string): RegExp => {
  let out = "";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i]!;
    if (c === "*" && glob[i + 1] === "*") {
      out += ".*";
      i++;
      if (glob[i + 1] === "/") i++;
    } else if (c === "*") out += "[^/]*";
    else if (c === "?") out += "[^/]";
    else out += c.replace(/[.+^${}()|[\]\\]/g, "\\$&");
  }
  return new RegExp(`^${out}$`);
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
      if (value !== "owned" || event.actor.role !== "member" || !event.mutating) return allow();
      const current = state.member(event.actor.name)?.current_task ?? null;
      const task = current === null ? null : state.task(current);
      if (task === null || task.files.length === 0) return allow();
      const globs = task.files.map(globToRegExp);
      const outside = event.paths.filter((p) => !globs.some((g) => g.test(p)));
      if (outside.length > 0)
        return refuse(`${outside.join(", ")} is outside the files of ${task.id} (${task.files.join(", ")}). Ask the owner of that file.`);
      return allow();
    },
  },
});
export default rule;
