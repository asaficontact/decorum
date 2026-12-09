# I-02: Word Frequency

Paradigm: Paradigm I. Agents: 5. Each agent submits the same answer.

## What each agent is told (its own data stands where {input_shard} is)

**Task: Word Frequency Count**

Count the TOTAL occurrences of the word "apple" across all agents' data.

**Your Data:**
You (Agent {agent_id}) hold: {input_shard}

**Algorithm:**
1. Count how many times "apple" appears in your local data
2. Coordinate with other agents to compute the global count

**Output:**
A single integer representing the total count of "apple".

**Communication Protocol:**
Topology: Star/Tree aggregation → broadcast.
All agents must submit the same final answer using submit_result(total_count).

## Answer format

ALL agents must submit their results using submit_result(answer). All agents should submit the same final answer after coordination.
