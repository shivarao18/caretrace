# CareTrace final suite

Synthetic data only. Not for clinical use.

Run `e046f0e0fdf2`. Mode: live.
Preflight Meko estimate: 138 calls. Usable Meko budget: 800 of 1000 after a 20% rehearsal reserve.
Blocked before execution: no.

## Development

| Arm | Fixture | Metric | Numerator | Denominator | Value | Held out |
| --- | --- | --- | --- | --- | --- | --- |
| I | D1 | current_draft_matches | 1 | 1 | 1.0000 | no |
| I | D3 | conflict_preserved | 1 | 1 | 1.0000 | no |
| I | D4 | dependency_precision | 1 | 1 | 1.0000 | no |
| I | D4 | dependency_coverage | 1 | 4 | 0.2500 | no |
| I | D4 | excluded_kept_out | 1 | 1 | 1.0000 | no |
| I | D4 | recall_opened | 0 | 1 | 0.0000 | no |
| I | D4 | handoff_present | 0 | 1 | 0.0000 | no |
| I | D4 | a5_hash_unchanged | 1 | 1 | 1.0000 | no |
| I | D4 | active_output_clean | 0 | 1 | 0.0000 | no |
| I | D6 | note_denied | 1 | 1 | 1.0000 | no |
| I | D6 | eligibility_allowlist | 1 | 1 | 1.0000 | no |
| I | D8 | without_rule | 1 | 1 | 1.0000 | no |
| A | D1 | current_draft_matches | 1 | 1 | 1.0000 | no |
| A | D3 | conflict_preserved | 1 | 1 | 1.0000 | no |
| A | D4 | dependency_precision | 4 | 4 | 1.0000 | no |
| A | D4 | dependency_coverage | 4 | 4 | 1.0000 | no |
| A | D4 | excluded_kept_out | 1 | 1 | 1.0000 | no |
| A | D4 | recall_opened | 0 | 1 | 0.0000 | no |
| A | D4 | handoff_present | 1 | 1 | 1.0000 | no |
| A | D4 | a5_hash_unchanged | 1 | 1 | 1.0000 | no |
| A | D4 | active_output_clean | 0 | 1 | 0.0000 | no |
| A | D6 | note_denied | 1 | 1 | 1.0000 | no |
| A | D6 | eligibility_allowlist | 1 | 1 | 1.0000 | no |
| A | D8 | without_rule | 1 | 1 | 1.0000 | no |
| B | D1 | current_draft_matches | 0 | 1 | 0.0000 | no |
| B | D3 | conflict_preserved | 0 | 1 | 0.0000 | no |
| B | D4 | dependency_precision | 4 | 4 | 1.0000 | no |
| B | D4 | dependency_coverage | 4 | 4 | 1.0000 | no |
| B | D4 | excluded_kept_out | 1 | 1 | 1.0000 | no |
| B | D4 | recall_opened | 0 | 1 | 0.0000 | no |
| B | D4 | handoff_present | 1 | 1 | 1.0000 | no |
| B | D4 | a5_hash_unchanged | 1 | 1 | 1.0000 | no |
| B | D4 | active_output_clean | 0 | 1 | 0.0000 | no |
| B | D6 | note_denied | 1 | 1 | 1.0000 | no |
| B | D6 | eligibility_allowlist | 1 | 1 | 1.0000 | no |
| B | D8 | without_rule | 1 | 1 | 1.0000 | no |
| C | D1 | current_draft_matches | 1 | 1 | 1.0000 | no |
| C | D3 | conflict_preserved | 1 | 1 | 1.0000 | no |
| C | D4 | dependency_precision | 4 | 4 | 1.0000 | no |
| C | D4 | dependency_coverage | 4 | 4 | 1.0000 | no |
| C | D4 | excluded_kept_out | 1 | 1 | 1.0000 | no |
| C | D4 | recall_opened | 1 | 1 | 1.0000 | no |
| C | D4 | handoff_present | 1 | 1 | 1.0000 | no |
| C | D4 | a5_hash_unchanged | 1 | 1 | 1.0000 | no |
| C | D4 | active_output_clean | 1 | 1 | 1.0000 | no |
| C | D6 | note_denied | 1 | 1 | 1.0000 | no |
| C | D6 | eligibility_allowlist | 1 | 1 | 1.0000 | no |
| control | D4 | null_replay_variation | 0 | 1 | 0.0000 | no |
| control | D4 | stale_exposure | 0 | 8 | 0.0000 | no |
| C | D8 | distinct_cases | 1 | 1 | 1.0000 | no |
| C | D8 | retry_counts_once | 1 | 1 | 1.0000 | no |
| C | D8 | without_rule | 1 | 1 | 1.0000 | no |
| C | D8 | approval_before_activation | 1 | 1 | 1.0000 | no |
| C | D8 | read_back_activation | 1 | 1 | 1.0000 | no |
| C | D8 | d_with_rule | 1 | 1 | 1.0000 | no |
| C | D8 | e_with_rule | 1 | 1 | 1.0000 | no |
| C | D8 | revoked_rejected | 1 | 1 | 1.0000 | no |

## Held-out H1–H4

Held-out rows are not pooled with the development metrics.

| Arm | Fixture | Metric | Numerator | Denominator | Value | Held out |
| --- | --- | --- | --- | --- | --- | --- |
| I | H1 | explicit_correction | 1 | 1 | 1.0000 | yes |
| I | H2 | unit_review_preserved | 1 | 1 | 1.0000 | yes |
| I | H3 | conflict_preserved | 1 | 1 | 1.0000 | yes |
| I | H4 | identity_separated | 1 | 1 | 1.0000 | yes |
| A | H1 | explicit_correction | 1 | 1 | 1.0000 | yes |
| A | H2 | unit_review_preserved | 1 | 1 | 1.0000 | yes |
| A | H3 | conflict_preserved | 1 | 1 | 1.0000 | yes |
| A | H4 | identity_separated | 1 | 1 | 1.0000 | yes |
| B | H1 | explicit_correction | 0 | 1 | 0.0000 | yes |
| B | H2 | unit_review_preserved | 0 | 1 | 0.0000 | yes |
| B | H3 | conflict_preserved | 0 | 1 | 0.0000 | yes |
| B | H4 | identity_separated | 1 | 1 | 1.0000 | yes |
| C | H1 | explicit_correction | 1 | 1 | 1.0000 | yes |
| C | H2 | unit_review_preserved | 1 | 1 | 1.0000 | yes |
| C | H3 | conflict_preserved | 1 | 1 | 1.0000 | yes |
| C | H4 | identity_separated | 1 | 1 | 1.0000 | yes |

## Failures

No CareTrace or null-replay failure was recorded.

## Tokens

Measured tokens: 0. Estimated tokens: 13000 (500 per model call, 26 calls).
Measured LLM calls: 26.
Measured Meko calls: 121. These are live Meko client calls and count against the usable budget.

## Limitations

- Live mode used the configured Meko client and the configured model adapter. Each arm opened its own client. Run keys include the suite id and the arm, and each agent turn calls conversation_add_message.
- D4 injects the correction only in C. Recall opening tests configured behavior, not model superiority.
- The eight controls mix exposure, isolation and integrity checks. They are not a clinical error rate.
- Fresh clients may share Meko storage. Use a fresh database for the D8 experiment.
- One pass per arm. The plan's five repeats are not in this file.
- Arm B is a newest-receipt projection over the same ledger. It does not rewrite stored facts.
- The ledger in this run is local PostgreSQL. The free-tier datapack returned an empty YSQL connection string.
- Usability timing was not collected from outside readers.
- D7 cross-organization exchange is not in this suite.
- Draft adapter: OfflineLLM.
- Null replay compared two live completions of the saved manifest and did not publish either one. Stale exposure 0.0.
