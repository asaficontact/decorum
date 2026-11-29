# Prime run monitoring audit: forum-difficult-20

Final result: **14 passed, 6 did not pass, 0 unresolved infrastructure outcomes, 0 active Prime sandboxes.** All 20 tasks received one agent solution attempt. Five solutions failed executed assertions; one solution failed dependency resolution before tests could execute.

- Job: `forum-difficult-20-20261030T053219Z`
- Backend: Prime Intellect; configured task concurrency: 10.
- Dataset: `swe-pro-hard-mix-20-14vh-4h-2m@8d02c6a1daca`.
- Started: 2026-10-30T05:32:20.033197+00:00; agent batch and original verification finished: 2026-10-30T06:55:06.928498+00:00.
- Batch elapsed: 1h 22m 47s. Final evidence reconciliation completed: 2026-10-30T07:00:21.745325+00:00.
- Model usage shown by the UI: **$29.75**. This excludes Prime infrastructure billing.
- Required checks accounted for: 2522; passed: 2502; explicit assertion failures: 15; blocked at solution build: 5. No absent check is silently counted as a pass.

## Infrastructure incidents and recovery

1. **Stored-image quota:** Prime rejected three image imports before any agent or VM started. The account reported a maximum of 10 stored images, distinct from its sandbox concurrency. The coordinator was paused briefly to prevent further submissions; running cloud agents continued. Quota-aware image admission now waits and evicts only unused Decorum cache entries while pinning images needed by active agents or their future verifiers. The three original errors were archived and the never-started tasks requeued. Existing background-job handles and deadlines were preserved. No solution attempt was restarted.
2. **Redis file collisions:** two NodeBB solutions contained added Redis runtime files already present as untracked files in the clean verifier image. The original patch application failed before tests. For each verifier-only recovery, the three colliding untracked baseline files were preserved in the new verifier sandbox, then the **entire unchanged original binary patch** was applied. The benchmark test package was unchanged. Both solutions passed: 2/2 and 291/291 required checks. Original result files, patch hashes, baseline-file hashes, recovery sandbox state, and regrade provenance are retained.
3. **Nested Mocha JSON:** the chat task's bundled regex parser truncated a complete error object and returned no test results. The saved raw output was decoded with JSONDecoder.raw_decode. It contained 74 executions / 73 unique check names, with one failed required check. Identical duplicate names were reconciled only after confirming their statuses agreed. All 73 required check names were accounted for. The corrected grade remains zero; no new execution was needed.
4. **Solution build failure:** Flipt's original verifier returned no parsed tests because the agent introduced invalid module versions. This is a solution failure, not a base-image repair opportunity. A separate explicit grade records the build stage and the five checks that could not execute. No dependency or solution code was fixed.
5. **UI reconciliation:** explicit recovered grades now finish a Prime trial in the viewer while preserving the original failed result and recording that the old grading error was superseded. The UI currently reports 14 passed, 6 not passed, 0 failed, 0 ungraded, 0 running.

## Non-passing solutions

### Collection operations repeatedly fetch the same metadata

`instance_ansible__ansible-de5858f48dc9e1ce9117034e0d7e7__88588f2f`

Nine new cache-behavior checks failed: cache creation, normalization of invalid content, permissions, and clearing. 8/17 new checks and 41/41 regression checks passed.

### Combine search results when the query is present in multiple successive messages

`instance_element-hq__element-web-ecfd1736e5dd9808e87911__a8c64cff`

The consecutive-message search-results test found duplicate rendered Between elements. 8/9 new checks and 17/17 regression checks passed.

### Invalid input handling and response consistency in chats and users API

`instance_NodeBB__NodeBB-445b70deda20201b7d9a68f7224da75__42f6e0a3`

The chat API reached Redis with invalid range arguments instead of returning the required invalid-data error. 3/4 new checks and 69/69 regression checks passed. A parser correction exposed the original assertion failure; no tests or agents were rerun.

### Lack of a public helper to build `multipart/form-data` request bodies

`instance_ansible__ansible-b748edea457a4576847a102756781__cc70e37b`

The multipart payload differed from the expected fixture at byte 6839. Four of five required tests passed; the remaining test reported an assertion failure.

### Make tracing sampling ratio and context propagators configurable

`instance_flipt-io__flipt-3d5a345f94c2adc8a0eaa102c189c0__77f18366`

The solution adds nonexistent OpenTelemetry module versions to go.mod, including aws/xray@v0.49.0 and b3@v0.49.0. The original verifier fails package setup before any required check executes. Independent public Go proxy requests confirm HTTP 404 for those additions and HTTP 200 for valid propagator modules. The five required checks are explicitly recorded as ERROR / executed=false, not as assertion failures. The original solution and verifier logs are preserved.

### Privileges do not declare their type, so nothing that exposes them can tell one kind from another

`instance_NodeBB__NodeBB-f1a80d48cc45877fcbadf34c2345dd9__9b9c8837`

Three privilege-label checks failed because the expected labelData label/type information was missing. The verifier returned explicit failed assertions.

## All task outcomes

| Task | Result | New checks | Regression checks | Grade source |
|---|---|---:|---:|---|
| **Title: Unable to accept post in post queue when the topic get merged** | passed | 1/1 | 96/96 | original verifier |
| **Title: Uploaded group and user cover and profile images are not fully cleaned up from disk when removed or on account deletion** ** | passed | 4/4 | 307/307 | original verifier |
| Centralize Email Validation State Management | passed | 5/5 | 190/190 | original verifier |
| Collection operations repeatedly fetch the same metadata | did not pass | 8/17 | 41/41 | original verifier |
| Combine search results when the query is present in multiple successive messages | did not pass | 8/9 | 17/17 | original verifier |
| Construct list `Seed` objects from JSON seed representations and align the seed-reference type name | passed | 3/3 | 0/0 | original verifier |
| Email confirmation cannot be validated or re-sent after some time passes | passed | 3/3 | 288/288 | verifier recovery |
| Fix incorrect parsing of hue percentages in `QtColor`. | passed | 2/2 | 983/983 | original verifier |
| Invalid input handling and response consistency in chats and users API | did not pass | 3/4 | 69/69 | verifier recovery |
| Lack of a public helper to build `multipart/form-data` request bodies | did not pass | 4/5 | 41/41 | original verifier |
| Make tracing sampling ratio and context propagators configurable | build failed | 0/4 | 0/1 | explicit build audit |
| Match authors on alternate\\_names/surname with birth/death date | passed | 4/4 | 4/4 | original verifier |
| Password change lacks current password verification. | passed | 1/1 | 0/0 | original verifier |
| Post cache access and slug existence checks behave inconsistently | passed | 2/2 | 0/0 | verifier recovery |
| Privileges do not declare their type, so nothing that exposes them can tell one kind from another | did not pass | 13/16 | 20/20 | original verifier |
| Provide Privilege-Aware Raw and Summary Post Retrieval Through the Posts API | passed | 6/6 | 111/111 | original verifier |
| Remove size from public image ID JWT | passed | 1/1 | 0/0 | original verifier |
| Restrict use of system-reserved tags to privileged users | passed | 1/1 | 148/148 | original verifier |
| Retain Common Publisher Abbreviation [s.n.] in MARC Records | passed | 1/1 | 58/58 | original verifier |
| Sign in with QR feature lacks feature flag control mechanism ### Description The Sign in with QR functionality appears unconditionally in both `SecurityUserSett | passed | 10/10 | 49/49 | original verifier |

## Validation and operating limits

- All original model.patch SHA-256 hashes still match. Every task snapshot and the shared frozen runtime match their launch hashes.
- Exactly one recorded agent background-job handle exists per task. The recovered image-admission tasks had no earlier agent/VM/job/patch/session.
- Model traces show no rate-limit or overload failure and zero recorded retry events. One Request was aborted event coincides with the NodeBB authority reaching its configured 48-minute wall-clock budget; its runtime recorded no errors and its 195-check verifier passed.
- The independent final Prime API check reports zero nonterminated sandboxes labelled with this run. Both extra verifier-only recovery VMs also have recorded successful deletion.
- Regression checks for the control-plane and viewer changes: **154 passed, 2 optional Docker checks skipped**. The initial socket-restricted test invocation could not bind local HTTP ports; the full permitted invocation passed.
- Cached images remain available for reuse. Their account storage quota is separate from VM concurrency. A larger stored-image allowance is needed to guarantee 20–30 simultaneous tasks with distinct images; otherwise admission may wait for image slots.
- This run is fully reconciled, but the Redis replay and Mocha/build classification recoveries were explicit operator workflows. They are not yet general automatic recovery features in the platform. Unattended future runs still need those cases hardened. Quota admission and safe cache reclamation are implemented and regression-tested.

## Evidence

- [Final per-task verifier audit](../../jobs/forum-difficult-20-20261030T053219Z/monitoring-verifier-audit.json)
- [Final live UI snapshot](../../jobs/forum-difficult-20-20261030T053219Z/monitoring-final-ui-snapshot.json)
- [Final Prime cleanup confirmation](../../jobs/forum-difficult-20-20261030T053219Z/monitoring-final-cloud-cleanup.json)
- [Image-admission recovery](../../jobs/forum-difficult-20-20261030T053219Z/image-quota-recovery.json)
- [Image cache evictions](../../jobs/forum-difficult-20-20261030T053219Z/image-evictions.jsonl)
- [Model-call health](../../jobs/forum-difficult-20-20261030T053219Z/monitoring-model-health.json)
- [Original/reconciled monitoring event log](../../jobs/forum-difficult-20-20261030T053219Z/monitoring-observations.jsonl)

Per-trial regrade/provenance.json files link each explicit correction to the original patch and result hashes. The final per-task audit and live UI snapshot supersede historical raw monitor summaries; those older summaries include two config-less verifier-recovery state directories and original unreconciled result files.
