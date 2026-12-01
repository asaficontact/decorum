// BR-17 (P1 03 section 8.2; F-25 to F-27). Thread type only. Changes who a post wakes; any other routed message
// (task and thread events) keeps its routing. Each handler receives the routing produced so far (F-27), so the
// recipients considered are the ones in `event.routing` (deliver and queue), minus the post's author.
// `all`: the routing is kept. `mentions`: deliver to the mentioned recipients only (`@all` mentions every
// recipient) and queue for nobody. `digest`: deliver to the mentioned recipients and queue for the others.
// Returns nothing when the routing would not change.
import type { RuleFactory, Routing } from "../../../kernel/src/api.ts";

const unique = (list: readonly string[]): string[] => [...new Set(list)];
const sameSet = (a: readonly string[], b: readonly string[]): boolean =>
  a.length === b.length && a.every((x) => b.includes(x));
const same = (a: Routing, b: Routing): boolean => sameSet(unique(a.deliver), unique(b.deliver)) && sameSet(unique(a.queue), unique(b.queue));

const rule: RuleFactory = ({ route }) => ({
  key: "thread.notify",
  scope: ["thread_type"],
  enforcement: "prevented",
  value: { kind: "enum", values: ["all", "mentions", "digest"] },
  default: "all",
  describe: {
    all: "Notices: a post in a thread of this type reaches every participant, as the kernel routes it by default.",
    mentions: "Notices: a post in a thread of this type reaches only the agents it mentions; @all mentions every participant.",
    digest: "Notices: a post in a thread of this type wakes the agents it mentions; the other participants read it at their next turn.",
  },
  on: {
    "message.route": (event, _state, value) => {
      const message = event.message;
      if (value === "all" || message.kind !== "post") return undefined;
      const author = message.post.author;
      const recipients = unique([...event.routing.deliver, ...event.routing.queue]).filter((a) => a !== author);
      const mentions = message.post.mentions;
      const deliver = mentions.includes("all") ? recipients : recipients.filter((a) => mentions.includes(a));
      const queue = value === "digest" ? recipients.filter((a) => !deliver.includes(a)) : [];
      const next: Routing = { deliver, queue };
      return same(next, event.routing) ? undefined : route(next);
    },
  },
});
export default rule;
