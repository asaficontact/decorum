# III-21: Distributed Sort

Paradigm: Paradigm III. Agents: 5. Each agent submits its own part of the result.

## What each agent is told (its own data stands where {input_shard} is)

**Task: Distributed Sorting**

Sort the global dataset so that Agent 0 holds smallest values, Agent {max_id} holds largest.

**Data Distribution:**
RANDOM - your data may belong to other agents' final ranges.

**Your Data (RANDOM):**
Agent {agent_id} holds: {input_shard}

**Algorithm:**
1. Determine value ranges for each agent
2. SHUFFLE data between agents
3. Each agent sorts their final range

**Output:**
Each agent submits their sorted portion (concatenated result should be fully sorted).

**Communication Protocol:**
Topology: All-to-All / Hash-based shuffle. Global data exchange required.
Each agent submits their own segment using submit_result(your_sorted_range).

## Answer format

ALL agents must submit their results using submit_result(answer). Each agent submits their own portion of the result.
