# CareTrace v7 verification

Synthetic data only. [WorkbenchLM walkthrough](../workbench/README.md)

## Results

- 85 Python tests passed. One Starlette dependency deprecation warning was recorded. Coverage includes reviewer-only controls, failure and retry, missing evidence, and duplicate submission checks.
- [Live evaluation](live/final-summary.md) ef15cf8da99b and [offline evaluation](offline/final-summary.md) 72aa90c31c37 matched on all 73 metric rows. All 23 CareTrace checks passed. Dependency coverage and precision were 4/4. Stale exposure was 0/8. The offline-recheck folder is historical v6 baseline evidence.
- Run 36aae377 returned all four revised artifacts with matching canonical bytes, SHA-256 values and message text. Its separate A5 event confirmed graph exclusion and snapshot equality.
- Instance 0509c4e7 returned four lifecycle events ending in revoked authorization and zero tasks after rejection.
- Each v7 text file indexed as one passage. Searching the matching datapack by filename returned the entire expected text as the first result. Both strings were identical to the files alongside this report. Retrieval was tested through Meka's API. The portal's generated answers still require separate evaluation.

## Meka usage

| Phase | Tool requests |
|---|---:|
| Four-arm live suite | 131 |
| Index checks, searches, events and artifact verification | 19 |
| Full-text comparisons | 4 |
| Total | 154 |

Includes 29 conversation appends, 17 memory searches, one explicit memory write and two evidence uploads. Totals are request counts for this release. Portal balances and provider token consumption were unavailable. No new datapacks or paid model calls. Both runs used deterministic drafting. The suite's model token estimate is a fixed projection.

The suite runs one pass per arm. Results describe synthetic fixtures and do not establish clinical accuracy. Local submission status indicates that the provider accepted an upload. It does not guarantee indexing or an accurate portal answer.
