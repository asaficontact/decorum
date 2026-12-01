# Decorum

**Evolving the rules, not the graph, of multi-agent collaboration.**
Course project for MAS.S62 Self-Evolving AI (Fall 2026): Anthony Baez, Max Holschneider, Tawab Safi.

Coding agents such as Claude Code and Codex now work as teams: a main agent spawns subagents, delegates and merges their work. Prior work automates the design of such teams by searching over *who talks to whom* (graphs, workflows, rosters). Decorum evolves *how agents talk* instead:

- **Forum.** The main agent manages threads (the full discussion of one task) and tasks (assign, accept, close with evidence). Several subagents may share a thread, and a successor inherits it. The topology emerges at runtime.
- **Rulebook.** A YAML file of typed primitives: visibility, handoff, closing, review, dissent, escalation and budget. The harness enforces them through tools and hooks. A free-text `norms:` field is prompt-only.
- **Outer loop.** A reflective optimizer reads scores, threads and traces, attributes failures to rules, and edits the rulebook.
- **Questions.** Does an evolved rulebook beat hand-designed topologies at equal budget (E1)? Does it resist a saboteur or a prompt-injected subagent, and is enforcement what protects it (E2)? Does it transfer from coding to multi-hop research (E3)? What does the optimizer need to read (E4)?

## Repository layout

| Path | What |
|---|---|
| [`docs/proposal/`](docs/proposal/) | Project proposal: NeurIPS 2026 style LaTeX (`main.tex`, `figure.tex`, `references.bib`) and the compiled `main.pdf` |
| [`docs/literature_review/`](docs/literature_review/) | Literature review in 7 themes, with notes, BibTeX and PDFs per theme, a merged `references.bib`, and `VALIDATION.md` |
| [`docs/mid_term_report/`](docs/mid_term_report/) | Mid-term report |
| [`docs/PRDs/`](docs/PRDs/) | Planning documents: phase 1 (kernel, rules, rulebook), phase 2 (the Evolver), the parallel work plan, and team status files under `status/` |
| [`base_forum/`](base_forum/) | The Pier adapter, the launchers (`scripts/run_baseline.sh`, `scripts/run_prime.py`), named datasets, the trace readers (`watch.py`, `summarize.py`) and the viewer. See [`base_forum/README.md`](base_forum/README.md) |
| [`decorum/`](decorum/) | The kernel (`kernel/`, on the pi coding agent) and its prompts, locked by `evolver/kernel.lock`; the version folders (`versions/v000-base`, rulebook `base-1`); the Evolver interface (`evolver/`: `check.sh`, `new_version.sh`, the guides and the shared contracts) |

The harness runs on DeepSWE and SWE-bench Pro, with a forum mode (a manager and its members, a plan of tasks, typed
threads, rules enforced through a hook bus) and three comparison modes (one agent alone, majority vote, peer review).
Phase 1 built the kernel in `decorum/kernel` and the version folders; phase 2 builds the Evolver on top. The
planning documents are in `docs/PRDs/`.

## Tests

```bash
base_forum/scripts/test_all.sh   # every suite; prints per-suite counts; fails on any failure or skip
```

## Building the proposal

```bash
cd docs/proposal
tectonic -X compile main.tex   # or: latexmk -pdf main.tex
```

The PDFs under `docs/literature_review/` are arXiv preprints, kept for the team's reading. If this repository is made public, replace them with links.
