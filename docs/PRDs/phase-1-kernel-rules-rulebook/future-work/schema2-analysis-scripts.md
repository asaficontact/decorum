# Cut 3: `analyze_job.py` and `compare_jobs.py` on schema 2 (deferred)

What is deferred: W5.5 (P1) and the P1 part of Q-M5-4.

What replaces them: the Evolver's `evaluate.sh` and `results.json` for scores, and the viewer's compare view
(W5.2) for side-by-side inspection. Both scripts keep working on schema 1 jobs as today.

Picking it up: port both onto the normalised view of `base_forum/scripts/trace_schema.py` (W5.1), then add the
Q-M5-4 P1 test on a schema 2 scripted job.
