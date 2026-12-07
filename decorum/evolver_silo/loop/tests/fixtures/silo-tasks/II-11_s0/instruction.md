# II-11: Prefix Sum

Paradigm: Paradigm II. Agents: 5. Each agent submits its own part of the result.

## What each agent is told (its own data stands where {input_shard} is)

**Task: Prefix Sum (Cumulative Sum)**

Compute the prefix sum (cumulative sum) of the entire array.

**Agent Ordering:**
Agent 0 → Agent 1 → ... → Agent {max_id} (sequential segments)

**Your Data (Position {agent_id}):**
{input_shard}

**Algorithm:**
- prefix_sum[i] = sum of all elements from index 0 to i
- You need the TOTAL SUM from all previous agents to adjust your local prefix sums

**Output:**
Each agent submits THEIR portion of the prefix sum array.

**Communication Protocol:**
Topology: Chain (0 → 1 → 2 → ... → {max_id}). Communicate with neighbors only.
Each agent submits their own segment using submit_result(your_prefix_sum_segment).

## Answer format

ALL agents must submit their results using submit_result(answer). Each agent submits their own portion of the result.
