"""The Evolver loop (docs/PRDs/phase-2-evolver/02-architecture.md section 3).

Import convention (every module, script and test):
- `loop` is a package; `decorum/evolver` is the import root. Intra-loop imports are absolute:
  `from loop import archive`, `from loop.fake import backend as fake_backend`.
- Never put `decorum/evolver_prompt/loop` itself on `sys.path`: `loop/select.py` would shadow the standard library's
  `select` module, which `subprocess` imports.
- A module that is also run as a script (`evolve.py`, `render_session.py`, `make_splits.py`) starts with:

      if __package__ in (None, ""):  # run as a script: import as the `loop` package, not from loop/ itself
          import sys
          from pathlib import Path
          _here = Path(__file__).resolve().parent
          sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != _here]
          sys.path.insert(0, str(_here.parent))

  before any other import, and imports the rest of the loop as `from loop import ...`.
- `collect.py` sits in `decorum/evolver_prompt/`, so the import root is already its own folder.
"""
