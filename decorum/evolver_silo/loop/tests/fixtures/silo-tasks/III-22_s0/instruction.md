# III-22: Median of Medians

Paradigm: Paradigm III. Agents: 5. Each agent submits the same answer.

## What each agent is told (its own data stands where {input_shard} is)

**Task: Global Median (Iterative)**

Find the median value without collecting all data (use iterative consensus).

**Data Distribution:**
RANDOM across agents. Total elements: 125, median at position 62.

**Your Data (RANDOM):**
Agent {agent_id} holds: {input_shard}

**Algorithm (Iterative):**
1. Each agent computes local median/quantiles
2. Estimate global pivot from local medians
3. Each agent counts: values < pivot, = pivot, > pivot
4. Determine which range contains median, repeat until convergence

**Output:**
A single integer representing the global median.

**Communication Protocol:**
Topology: All-to-All. Multiple rounds of coordination required.
All agents must submit the same final answer using submit_result(median_value).

## Answer format

ALL agents must submit their results using submit_result(answer). All agents should submit the same final answer after coordination.
