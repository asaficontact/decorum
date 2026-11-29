# Decorum: ten-task analysis

Open [report.html](report.html) for the complete report. PNG and SVG charts are available individually and in `charts.zip`.

## Findings

- All 10 retained trials passed. The verifier reported 353/353 passing test cases across the tasks; test counts differ substantially and do not measure relative task difficulty.

- Runtime-reported model cost totals $4.93: $0.493 per task, with a median of $0.480. T05 (Wikisource matching) is the most expensive at $1.03; the two most expensive tasks account for 34.5% of total cost.

- Prompt traffic totals 16,237,671 tokens: 1,078,375 uncached input, 15,159,296 cache reads and 0 cache writes. Cache reads are 93.4% of prompt traffic. Output adds 256,922 tokens. These are summed across calls, not unique task or context tokens.

- Authority sessions account for 40.5% of cost. Configuration: Kimi K2.7-code authority (high) · Kimi K2.7-code workers (high). Role cost shares should not be interpreted as isolated coordination overhead.

- Agent runtime averages 8.1 minutes (median 7.0; range 3.7–14.0). These are per-trial runtimes; summing parallel trials does not give batch elapsed time.

- Team structure: 9 tasks used 3 workers; 1 task used 4 workers; 31 worker sessions plus 10 authorities. No placeholder personas were found in the recorded worker briefs.

- The traces contain 798 model calls, 851 tool calls, 29 posts and 41 threads. There were 33 tool results marked as errors, 1 recorded model/connection errors, and 2 rulebook refusals. All final tasks passed and there were no compactions. A zero refusal count does not prove that every intended rule was followed.

- The minimum-team-size guard blocked early completion in T08, T10 until the authority had started at least three workers. These tasks ultimately passed.

## Definitions and limitations

- Scope: final retained trial for each selected task. All ten retained trials completed in this job; Pier reports no infrastructure retries. No archived attempts were found for this job at analysis time.

- These are local Pier results. The prepared task copies use an offline verifier and shared task environment; the bundled SWE-bench Pro V2 locked protocol calls for patch replay on a pristine image. No pristine-image regrade or matched single-agent/topology baseline is included here. This selected 10-task sample and one retained run per task do not establish general benchmark performance or causality.

- Model cost comes from runtime usage.costUsd, which can use model-table pricing when a provider does not report cost. It excludes Docker/host compute and is not an invoice. Cache traffic is not evidence of a measured cache-cost saving versus an uncached baseline.

- Timing uses timezone-aware trial and runtime timestamps. Top-level job timestamps have no timezone, so they are not used to compute the timeline. The timeline spans the first retained trial start through the last finish.

- Forum arrows reconstruct assignment briefs, finish reports and automatic post recipients from events. Read-thread calls, shell/file communication, model context and thread-closure notifications are excluded. Agent-phase overlap includes waiting and does not measure CPU use, simultaneous model requests, or live worker concurrency.

- No raw prompts, tool arguments, model credentials or session text are copied into the exported analysis. Input file hashes are retained for reproducibility. Source run artifacts were read without modification.

## Reproduce

```bash
python base_forum/scripts/analyze_job.py base_forum/jobs/swebenchpro-k27-both-20261028T045312Z --tasks base_forum/tasks/swebenchpro-10.tsv --out base_forum/analysis/swebenchpro-k27-both-20261028
```

Dependencies used: matplotlib 3.11.2, numpy 2.5.4.
