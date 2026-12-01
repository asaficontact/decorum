# Prompt templates

Nunjucks templates for every text the kernel sends an agent in forum mode (`04-tools-prompts-and-content.md`
section 2, TP-1 to TP-10). Single, vote and peer-review prompts are not here: they stay in
`kernel/src/modes/evomas.ts`, byte-identical (K-6, Q-M4-23). Everything in this folder is in the kernel hash
(V-3), this README and `check_templates.mjs` included.

| Template | Rendered for |
|---|---|
| `manager.md.j2` | The manager's system prompt, appended to pi's own |
| `member.md.j2` | Each member's system prompt, appended to pi's own |
| `reference_guide.md.j2` | The reference guide; its output is the `reference_guide` variable of the two above |
| `brief.md.j2` | A member's prompt when one of its tasks starts |
| `digest.md.j2` | Messages delivered to an agent (the lines are formatted by the kernel, 04 section 1.5) |
| `nudge.md.j2` | The kernel's re-prompt to a member whose turn ended with its task in progress (H-10) |
| `refusal.md.j2` | A refused action's tool error, `Refused by the rulebook (<rule key>): <reason>` (T-2) |
| `manager_sent_back.md.j2` | The re-prompt to the manager when `trial.end` is refused (H-2) |

The manager and member prompts are policy-free (TP-6): they say who the agent is, how plans, tasks, threads,
requests and refusals work, the commit policy and how the trial ends. Anything a rule or kernel option could
change is said only by that key's `describe` sentence, in the reference guide.

## Variable header

Every template begins, at byte 0, with a Nunjucks comment that declares its variables (TP-3):

```
{#
decorum-template: brief.md.j2
Rendered for: ... (free text)
@var task: {id: string, title: string, files: list[string]} -- The task that starts.
@var thread: {id: string, type: string}|null -- The task's thread, or null when it has none.
-#}
```

- The comment closes with `-#}`, which drops the newline after it (Nunjucks does not apply `trimBlocks` to
  comments).
- `decorum-template: <file name>` names the file. Lines that do not start with `@var` are free text.
- One declaration per line: `@var <name>: <type> -- <meaning>`. The name matches `[a-z_][a-z0-9_]*`; the type
  ends at the first ` -- `.
- Types: `string`, `int`, `bool`, `null`, `list[<type>]`, `{<field>: <type>, ...}` and unions `<type>|<type>`.
  Object fields are exact: the context object has every declared field and no other.
- Declared names are the template's top-level context keys. Loop variables (`{% for x in ... %}`) and `set`
  names are local and may not reuse a declared name.

Contract (what the kernel's TP-3 test asserts, and what `check_templates.mjs` checks statically today):

1. Every variable the template uses is declared, and every declared variable is used.
2. Every attribute read (`task.id`, `d.summary` inside `{% for d in task.depends_on %}`) is a declared field.
3. Only the TP-1 subset is used: `{{ }}`, `if`/`elif`/`else`, `for`, `set`, the filters `join`, `trim`,
   `length`, `default`, and `loop.*`. No `include`: the reference guide is rendered first and passed in as text.
4. The fixture context (`kernel/test/fixtures/templates/<name>.json`) has exactly the declared keys, with values
   of the declared types.

## Rendering (for `prompts.ts`)

- One environment per trial: `new nunjucks.Environment(new FileSystemLoader(<this folder>), { autoescape: false,
  throwOnUndefined: true, trimBlocks: true, lstripBlocks: true })` (TP-2).
- Before rendering, compare the context's keys with the header's declarations and throw on a missing or an
  extra key, naming it (Q-M2-3, folded into Q-M4-18). Nunjucks alone is not enough: `throwOnUndefined` fires
  only when an undefined or null value is printed, not in `{% if %}` or `{% for %}`. A nullable variable is
  always tested with `{% if %}` before it is printed.
- Strip trailing whitespace from the result (`trimEnd()`); files end with a newline.
- `renderChecked`, `parseHeader` and `assertContext` in `check_templates.mjs` are the reference implementation.
- The reference guide's context is built from the version's rules and kernel options only (value, enforcement
  class, `describe` sentence). It never depends on `--rule-mode`, so the guide is byte-identical under every
  mode (K-7a, Q-M4-6). `sentence: null` is reserved for the P2 `silent` mode (key and value only).
- Rule lines: `value` is the YAML scalar text of the value (`false`, `3`, `null`, `self`); `enforcement` is
  `prevented`, `detected` or `prompt` for a rule (R-13a) and `kernel` for a kernel option.

## Forum marker (TP-10)

The manager and member system prompts end with the line

```
<!-- decorum-agent: <name> role: <role> -->
```

with role `manager` or `member` (`<!-- decorum-agent: manager role: manager -->`,
`<!-- decorum-agent: m2 role: member -->`). The harness and `faux.ts` find it with
`/^<!-- decorum-agent: (\S+) role: (manager|member) -->$/m` anywhere in the system prompt (pi may append text
after it). Comparison-mode prompts carry no marker.

## Reserved policy phrases (C-4)

`kernel/test/reserved_phrases.txt` lists phrases that state policy. None may appear in these templates, the
playbook (`versions/<v>/playbook/**`) or, as checked here, the role cards.

## Checking

```
node decorum/prompts/check_templates.mjs [--out <dir>]
```

Runs the static contract, the marker, reserved-phrase and role-card checks. When Nunjucks is installed
(`decorum/kernel/node_modules`, `base_forum/runtime/node_modules`, or `NUNJUCKS_DIR=<a node_modules folder>`)
it also renders every template with its fixture context and the other branches of each template, checks that
dropping any variable throws, and checks the output for stray blank lines and trailing spaces; `--out` writes
the rendered texts (with the real playbook and the rendered guide inside the manager and member prompts) for
review.

The fixture contexts' tool lines and kernel-option sentences are proposals for `tools/*` and `options.ts`;
the rule sentences are those of the `v000-base` rule files.
