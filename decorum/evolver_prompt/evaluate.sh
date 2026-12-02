#!/usr/bin/env bash
# evaluate.sh: the one evaluation command (contracts/cli.md section 5; phase 1 E-15, E-16).
#
#   decorum/evolver_prompt/evaluate.sh <version> <dataset file> [--attempts n] [--tasks id,id,...|@file]
#       [--mode forum|single|vote|peer-review|lead] [--backend local|prime|faux] [--rule-mode <entry>]...
#       [--concurrency n] [--max-cost-usd x] [--abort-after-invalid n] [--retry-infra n] [--resume] [--out dir]
#       [--no-manifest-write] [--allow-unlocked] [--dry-run]
#
# A thin wrapper: everything (arguments, launch, scoring, results.json) is collect.py's. Exit 0 complete, 3 stopped
# by a cap, 2 usage or environment error, 1 crash. The prompt Evolver calls it with --mode lead (loop/config.yaml eval.mode).
set -u
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/collect.py" evaluate "$@"
