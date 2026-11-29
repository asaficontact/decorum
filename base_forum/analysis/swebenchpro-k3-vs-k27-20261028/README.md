# K3 authority vs K2.7 authority

Open [report.html](report.html) for all figures, paired data, and configuration checks.

- Both runs passed all 10 identical selected tasks. Each reported 353/353 passing verifier test cases, with no final task errors or pending trials.

- Model cost fell from $6.29 to $4.93: $1.36 saved (21.6%). K2.7 was cheaper on 7/10 tasks. Cost per passed task fell from $0.629 to $0.493; median task cost changed from $0.402 to $0.480.

- Median agent runtime fell from 9.76 to 7.00 minutes (-28.3%). Summed agent runtime fell from 106.58 to 80.62 minutes (-24.4%). K2.7 was faster on 8/10 tasks. These are observations, not an isolated model-speed benchmark.

- Prompt traffic rose from 13,575,514 to 16,237,671 tokens (+19.6%), while output changed from 263,451 to 256,922 (-2.5%). Cache reads were 92.2% vs 93.4% of prompt traffic. Lower cost did not require lower prompt traffic.

- Authority cost changed from $3.98 to $2.00 (-49.9%). Worker cost changed from $2.31 to $2.94 (+26.9%), although the worker model and thinking setting stayed the same.

- Workers changed from 32 to 31, threads from 39 to 41, posts from 36 to 29, and forum deliveries from 115 to 96. Placeholder briefs fell from 3 to 0; this is a briefing flag, not a contribution score.

- Model calls rose 756 → 798; tool calls 808 → 851; tool-error flags 26 → 33 (3.2% → 3.9%). Recorded model/connection errors were 2 → 1, and rulebook refusals 0 → 2. Both still passed every task.

- In the K2.7 run, the minimum-team-size guard blocked early completion in T08, T10; the authority then reached the required three-worker minimum and both tasks passed.

## Limits

- The authority changed from Kimi K3/max to Kimi K2.7-code/high. This compares two configurations, not model size alone. Workers stayed Kimi K2.7-code/high; both used base-0, concurrency three, each task's own resources, and the same runtime limit.

- One retained trial per task and ten selected tasks provide descriptive evidence, not a statistically robust equivalence or non-inferiority result. There is no single-agent or alternate-topology control, so these runs do not establish that the team approach caused the passes.

- The earlier run includes a later successful FnToCLI rerun after an installer fix; two failed image-build attempts were removed. Earlier statistics describe final completion, not first-attempt 10/10 success. K2.7 has ten completed trials, zero Pier retries, and no archived attempts found.

- Retained-trial spans are 78.6 vs 42.4 minutes, but the earlier span contains the repair gap. Summed environment setup was 25.8 vs 10.7 minutes; the installer and image cache state differed or were uncontrolled. Use agent runtime to compare observed solving time; neither timing view isolates model speed.

- These are local Pier grades using prepared offline verifiers and a shared agent/test environment. No pristine-image patch replay under the SWE-bench Pro V2 locked protocol was performed for this analysis.

- Costs are runtime usage.costUsd (possibly model-table pricing), not provider invoices, and exclude host/container compute. Prompt traffic sums all calls and repeated context. Cache bucket differences do not establish an uncached counterfactual saving.

- Forum deliveries reconstruct assignment briefs, finish reports, and automatic post recipients. They exclude read-thread calls, file/shell communication, and closure notifications. Counts do not measure collaboration quality. Tool errors can include intentional negative checks.

- Run artifacts were only read. Exported figures/data contain aggregate metrics and identifiers, without raw prompts, tool arguments, credentials, or session text. Source hashes, configuration checks, and reconciliation evidence are included.

## Reproduce

```bash
python base_forum/scripts/compare_jobs.py base_forum/jobs/swebenchpro-forum-base-0-20261028T025204Z base_forum/jobs/swebenchpro-k27-both-20261028T045312Z --baseline-repaired-task 6afdb09d --tasks base_forum/tasks/swebenchpro-10.tsv --out base_forum/analysis/swebenchpro-k3-vs-k27-20261028
```
