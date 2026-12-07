# II-12: Moving Average

Paradigm: Paradigm II. Agents: 5. Each agent submits the same answer.

## What each agent is told (its own data stands where {input_shard} is)

**Task: Moving Average (Window=3)**

Compute a moving average with window size 3 for all valid positions.

**Agent Ordering:**
Agents in a LINE: 0 ↔ 1 ↔ 2 ↔ ... ↔ {max_id} (consecutive data)

**Your Data (Position {agent_id}):**
{input_shard}

**Algorithm:**
For each element (except first and last globally): avg = (prev + curr + next) / 3
- You need BOUNDARY elements from neighbors to compute averages at segment edges

**Output:**
The complete moving average array (excluding first and last positions).

**Communication Protocol:**
Topology: Chain (0 ↔ 1 ↔ ... ↔ {max_id}). Exchange boundaries with neighbors.
All agents must submit the same final answer using submit_result(global_moving_averages).

## Answer format

ALL agents must submit their results using submit_result(answer). All agents should submit the same final answer after coordination.
