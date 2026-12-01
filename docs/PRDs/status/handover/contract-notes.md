# Contract notes: candidates for the next contract round

Items found while building against the frozen contracts (`decorum/evolver/contracts/`, tag `phase1-contracts`). None
is a change yet; each goes through `contracts/CHANGELOG.md` "How a contract changes" if it is taken up.

- `cli.md` 5.3 ("What `<out>` holds") lists `results.json`, `evaluate.log` and `jobs/<job>/`. `evaluate.sh` (E5)
  also keeps two transient files there: `.evaluate.lock` (held for the whole call, so two calls cannot share an out
  folder; removed when the call ends) and `launcher.json` (the running launcher's process group id and start time,
  so a `--resume` after a SIGKILL can end an orphaned launcher; removed when the job ends). Candidate: name both in
  5.3. Source: E5 review rounds 1 and 2; `docs/PRDs/status/handover/WE5.8-evaluate-text.md`.
