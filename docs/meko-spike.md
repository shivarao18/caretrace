# Meko spike

Synthetic data only. Not for clinical use.

Run this in a disposable datapack and fill one row per probe. Do not paste API keys, raw portal captures, or clinical text. `python -m app smoke --live` prints a redacted report you can copy from. This file starts blank because the spike has not been executed in this environment.

| Probe | Deployment | Date | Tool schema | Redacted request id | Result | Fallback |
| --- | --- | --- | --- | --- | --- | --- |
| Ledger transaction, rollback, recursive query, unique constraint | | | | | | Local or AMP Postgres. Say which. |
| `memory_add` then search from another agent in the same workspace | | | | | | Approved shared knowledge if promotion is unavailable. |
| `conversation_create`, `conversation_add_message`, `conversation_get` | | | | | | Keep the allowed input manifest locally. Treat extracted text as untrusted. |
| Knowledge upload, indexing, search, document id mapped to a ledger source | | | | | | Wait for indexing. Reject unmapped text. |
| `artifact_put` / `artifact_get` SHA-256 round trip and expiry | | | | | | Keep a local immutable copy. |
| Trace reference on the saved conversation | | | | | | Record conversation, agent, run, and timestamp. Portal lookup is manual. |
| `memory_promote`, `selflearning_status` or `selflearning_verify` permissions | | | | | | Use a reviewed rule in `ct-learnings` if native feedback is off. |

Quota: check Settings > Usage before a live run. Free reference limits are 1,000 context searches, 1,000 memory searches, 1,000 knowledge searches, 10,000 memory adds, and 1,000 conversation turns. Do not spend them from pytest.

Stop condition from the plan: if a real second-session read or an authorized trace cannot be shown, fix that integration before treating the local double as a substitute for the submission.
