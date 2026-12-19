# CareTrace v6 verification

Synthetic data only. See [WorkbenchLM prompts and expected results](../workbench/README.md).

## Results

- 80 Python tests passed in an isolated PostgreSQL database. One dependency deprecation warning came from Starlette. Tests cover reviewer access, payer denial, copy prompt rendering without Meka calls, rejection after revocation, legacy memory read-back and suppression of a false exclusion claim when the snapshots differ.
- Live suite 28d46ea214e6 and offline suite d65c662c4cc1 matched on 72 of 73 metric rows. All 23 CareTrace checks passed. Dependency precision and coverage were 4/4. Eight probes recorded zero stale exposures.
- Clinical run a9d36ebe returned four revision messages and four artifacts whose canonical bytes and SHA-256 hashes matched the ledger. A separate A5 unchanged event reported impact exclusion and an unchanged snapshot.
- Rule instance 6189aa5d returned approved, active, revoked and reuse_rejected events. The last event retained revoked authorization and recorded zero tasks. The published record condition was stopped with a missing stop date.
- Both guides completed indexing. Clinical search needed a more specific query to surface the v6 guide. Older guides remain in place.

## Baseline correction

The original CSVs preserve one difference. Arm B scored 0 live and 1 offline on H1. Its newest-receipt projection broke equal knowledge timestamps with random IDs. The corrected policy checks source receipt time before stable labels. A local read of all four H1 records in the saved live evaluation selected the explicit correction. A [fresh offline pass](offline-recheck/final-summary.md) also scored 1. The live API calls were not repeated for this local SQL change. All CareTrace scores were unchanged.

## Meka usage

| Phase | Tool requests |
|---|---:|
| Guide setup | 6 |
| Live evaluation | 125 |
| Verification and retrieval | 21 |
| Total | 152 |

The total includes 29 conversation appends, 17 memory searches, one memory write and seven knowledge searches. These are observed requests, not a portal balance. No paid OpenAI calls or additional datapacks were used. Both suites used deterministic drafts. The estimated tokens in the generated summaries are a projection, not measured Workbench usage.

The live evaluation used the Meka API. Portal-generated answers were not tested. Each suite ran one pass per arm and excludes cross-organization exchange and clinical accuracy claims. The v6 reviewer page was checked with the FastAPI test client. The app does not grant execution authority to portal responses.
