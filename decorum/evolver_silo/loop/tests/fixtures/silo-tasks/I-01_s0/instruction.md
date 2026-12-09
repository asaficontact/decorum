# I-01: Global Max

Paradigm: Paradigm I. Agents: 5. Each agent submits the same answer.

## What each agent is told (its own data stands where {input_shard} is)

**Task: Global Maximum**

Find the GLOBAL MAXIMUM value across all agents' data.

**Your Data:**
You (Agent {agent_id}) hold: {input_shard}

**Algorithm:**
1. Compute the maximum in your local shard
2. Coordinate with other agents to determine the global maximum

**Output:**
A single integer representing the global maximum value.

**Communication Protocol:**
Topology: Star/Tree aggregation → broadcast.
All agents must submit the same final answer using submit_result(global_max).

## Answer format

ALL agents must submit their results using submit_result(answer). All agents should submit the same final answer after coordination.
