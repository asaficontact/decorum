# Decorum: ten-task analysis

Open [report.html](report.html) for the complete report. PNG and SVG charts are available individually and in `charts.zip`.

## Findings

- All 10 retained trials passed. The verifier reported 353/353 passing test cases across the tasks; test counts differ substantially and do not measure relative task difficulty.

- Runtime-reported model cost totals $6.29: $0.629 per task, with a median of $0.402. T05 (Wikisource matching) is the most expensive at $1.72; the two most expensive tasks account for 44.9% of total cost.

- Prompt traffic totals 13,575,514 tokens: 704,862 uncached input, 12,515,840 cache reads and 354,812 cache writes. Cache reads are 92.2% of prompt traffic. Output adds 263,451 tokens. These are summed across calls, not unique task or context tokens.

- Authority sessions account for 63.3% of cost. This mixes the Kimi K3 authority and Kimi K2.7-code workers, so cost shares should not be interpreted as token shares or isolated coordination overhead.

- Agent runtime averages 10.7 minutes (median 9.8; range 5.9–20.3). These are per-trial runtimes; summing parallel trials does not give batch elapsed time.

- Eight tasks started three workers and two tasks started four: 32 worker sessions plus 10 authorities. T03, T04 and T05 each contain a worker with a placeholder persona. This is a briefing-quality flag, not a claim that the worker contributed nothing; at least one such worker implemented code.

- The traces contain 756 model calls, 808 tool calls, 36 posts and 39 threads. There were 26 tool results marked as errors and 2 recorded model/connection errors, but no final task errors, compactions, or recorded rulebook refusals. A zero refusal count does not prove that every intended rule was followed.

## Definitions and limitations

- Scope: final retained trial for each selected task. FnToCLI (T06) was rerun after an installer repair; two failed image-build attempts were removed. Their build time is not part of these per-trial statistics. This is final 10/10 completion, not first-attempt 10/10 success. Pier's retry counter does not include that manual recovery.

- These are local Pier results. The prepared task copies use an offline verifier and shared task environment; the bundled SWE-bench Pro V2 locked protocol calls for patch replay on a pristine image. No pristine-image regrade or matched single-agent/topology baseline is included here. This selected 10-task sample and one retained run per task do not establish general benchmark performance or causality.

- Model cost comes from runtime usage.costUsd, which can use model-table pricing when a provider does not report cost. It excludes Docker/host compute and is not an invoice. Cache traffic is not evidence of a measured cache-cost saving versus an uncached baseline.

- Timing uses timezone-aware trial and runtime timestamps. Top-level job timestamps have no timezone, so they are not used to compute the timeline. The timeline includes the later repair/rerun gap and does not reconstruct deleted attempts.

- Forum arrows reconstruct assignment briefs, finish reports and automatic post recipients from events. Read-thread calls, shell/file communication, model context and thread-closure notifications are excluded. Agent-phase overlap includes waiting and does not measure CPU use, simultaneous model requests, or live worker concurrency.

- No raw prompts, tool arguments, model credentials or session text are copied into the exported analysis. Input file hashes are retained for reproducibility. Source run artifacts were read without modification.

## Reproduce

```bash
python base_forum/scripts/analyze_job.py base_forum/jobs/swebenchpro-forum-base-0-20261028T025204Z --tasks base_forum/tasks/swebenchpro-10.tsv --out base_forum/analysis/swebenchpro-10-20261028
```

Dependencies used: matplotlib 3.11.2, numpy 2.5.4.
