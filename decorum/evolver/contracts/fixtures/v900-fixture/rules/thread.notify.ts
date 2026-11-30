// BR-17. Changes who is woken by a post; posts only.
import type { RuleFactory } from "../../../kernel/src/api.ts";

const rule: RuleFactory = ({ route }) => ({
  key: "thread.notify",
  scope: ["thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["all", "mentions", "digest"] },
  default: "all",
  describe: {
    all: "Notices: a post in a thread of this type reaches every participant.",
    mentions: "Notices: a post in a thread of this type reaches only the agents it mentions; @all mentions every participant.",
    digest: "Notices: a post wakes only the agents it mentions; other participants read it at their next turn.",
  },
  on: {
    "message.route": (event, state, value) => {
      const message = event.message;
      if (value === "all" || message.kind !== "post") return undefined;
      const thread = state.thread(message.thread);
      const participants = thread === null ? [] : thread.participants;
      const author = message.post.author;
      const named = message.post.mentions.includes("all")
        ? participants
        : message.post.mentions.filter((m) => m !== "all");
      const deliver = [...new Set(named)].filter((a) => a !== author);
      const queue = value === "digest" ? participants.filter((a) => a !== author && !deliver.includes(a)) : [];
      return route({ deliver, queue });
    },
  },
});
export default rule;
