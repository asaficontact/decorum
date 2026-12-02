# Prompt templates

Nunjucks templates for every text the kernel sends an agent in forum mode (`04-tools-prompts-and-content.md`
section 2, TP-1 to TP-10). The comparison modes' prompts are not here (K-6, Q-M4-23). This folder is in the
kernel hash (V-3).

| Template | Rendered for |
|---|---|
| `manager.md.j2` | The manager's system prompt, appended to pi's own; ends with the TP-10 marker |
| `member.md.j2` | Each member's system prompt, appended to pi's own; ends with the TP-10 marker |
| `reference_guide.md.j2` | The reference guide; its output is the `reference_guide` variable of the two above |
| `brief.md.j2` | A member's prompt when one of its tasks starts |
| `digest.md.j2` | Messages delivered to an agent (lines formatted by the kernel, 04 section 1.5) |
| `nudge.md.j2` | The kernel's re-prompt to a member whose turn ended with its task in progress (H-10) |
| `refusal.md.j2` | A refused action's tool error, `Refused by the rulebook (<rule key>): <reason>` (T-2) |
| `manager_sent_back.md.j2` | The re-prompt to the manager when `trial.end` is refused (H-2) |
| `lead.md.j2` | Lead mode only: the lead's fixed frame (team tools, caps, roles), followed by the version's `playbook/lead.md`; ends with the lead-mode marker |
| `subagent.md.j2` | Lead mode only: each subagent's frame, followed by its role card; ends with the lead-mode marker |

Each template begins with a `{# ... -#}` header declaring its variables, one `@var <name>: <type> -- <meaning>`
per line (TP-3). The header format, the context check and the environment are in `kernel/src/templates.ts`;
the render functions in `kernel/src/prompts.ts`; the contract test, fixtures and approved snapshots in
`kernel/test/templates.test.ts`, `kernel/test/fixtures/templates/` and `kernel/test/templates/`.

The manager and member prompts are policy-free (TP-6): anything a rule or kernel option could change is said
only by that key's `describe` sentence, in the reference guide. `kernel/test/reserved_phrases.txt` lists
phrases these templates, the playbook and the role cards may not contain (C-4).
