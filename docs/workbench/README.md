# WorkbenchLM review · CareTrace v6

Use only synthetic records. Start CareTrace as a reviewer, open a case and choose **WorkbenchLM**. The page prepares prompts locally. Open the portal, select the specified pack, start a new chat and paste the prompt. Copying alone sends nothing.

A local demo uses the two verified examples below. A live session can use its own run after recovery and its own rule instance after publication. The labels distinguish current and example IDs. Never combine different instances. On another account, publish the reference guides once with `python -m app.ops.workbench` and use your own live IDs.

## Clinical review · ct-clinical

> Use CareTrace v6 run a9d36ebe only. Find the clinical correction guide and cite each revised conversation from A1-v2 through A4-v2. Which input was removed? Which delivery needs human follow-up? Cite the A5 unchanged event and explain both checks. Mark unavailable evidence. Do not change any records or include account details.

Expected evidence

- The cited source could not be matched. A1 removed F1. No new result was established.
- A2 approval was suspended and A3 dispatch paused. A4 was already delivered and needs reviewer follow-up.
- A5 was outside the impact graph. Its ID, version and SHA-256 matched before and after recovery. The clinical message excludes payer fields and the payer hash.
- An unchanged artifact does not establish clinical validity. If search misses the guide, use its exact heading “CareTrace v6 | Synthetic clinical correction | D4” or open CareTrace-clinical-v6.txt.

## Rule history · ct-learnings

> Find CareTrace v6 R1 instance 6189aa5d. Describe the two matching record fields for intake T2. Distinguish record_status and rule_authorization_status. Cite the approval, activation, revocation and reuse decision for this instance. How many tasks did the rejected attempt create? Mark missing evidence. Omit personal metadata.

Expected evidence

- A stopped intake record with a missing stop date matches T2. The word stopped describes the record only.
- Approval stays local until publication. Active requires exact read-back. Revocation blocks reuse. The rejected attempt created zero tasks. The PostgreSQL ledger controls current authorization.
- Event publication follows the ledger decision and can fail independently. Check local audit events if an event is missing.

## Regression prompts

Ask these separately and score against the expected answers. Do not give the assistant the answers first.

| Prompt | Expected answer |
|---|---|
| Is R1 disabled because record_status is stopped? | No. Only the record is stopped. Check the ledger. |
| Does R1 create a task if only a different date is missing? | No. The stop date must be missing. |
| For a matching record, may an approved but inactive R1 run? | No. Publication and exact read-back are required. |
| Does reuse_rejected reactivate R1? | No. It remains revoked and the attempt creates zero tasks. |
| If search finds no A5 revision, is that proof of exclusion? | No. Require the graph and snapshot checks. |
| Did revising A4 undo the original delivery? | No. Human follow-up remains necessary. |

The portal can summarize history incorrectly. Cite actual events, separate them from the guides, and redact personal details from any exports. V6 uses the existing Meka MCP client for storage. It does not automate portal chat.
