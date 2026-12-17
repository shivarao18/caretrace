# Meko spike

Synthetic data only. Not for clinical use.

Verified from the free-tier account on Dec 17, 2026. Rows that were not repeated in that check stay blank. Do not paste API keys, raw portal captures, or clinical text.

| Probe | Deployment | Date | Tool schema | Redacted request id | Result | Fallback |
| --- | --- | --- | --- | --- | --- | --- |
| Ledger transaction, rollback, recursive query, unique constraint | Local PostgreSQL. `meko_default_datapack` returned an empty `datapack_ysql_connection_string`, an empty username, and an empty `universe_id`. No `amp_*` MCP tools are exposed on this free-tier account. | 2026-12-17 | | | Ledger stays on local Postgres. | Local Postgres. AMP was not available. |
| `memory_add` then search from another agent in the same workspace | Meko free tier | 2026-12-17 | memory tools | Conversation `a510c81913de462c8988a533af216c38` wrote memory `00099137-526a-4ef2-9c6f-fa98ef037412`. Marker `ledger-probe-kestrel-1742`. Stored `2026-12-17T19:04:30Z` (2:04 PM ET). | Conversation `a50a53ce632a44fe9823b3354ffab88d` retrieved that memory unfiltered. | |
| `conversation_create`, `conversation_add_message`, `conversation_get` | Meko free tier | 2026-12-17 | conversation tools | | A memory-only write shows on the Memories tab and the Langfuse span. The portal conversation list shows the thread after `conversation_add_message`. Live agent runs in `app/context/` call that tool. | Keep the allowed input manifest locally. Treat extracted text as untrusted. |
| Knowledge upload, indexing, search, document id mapped to a ledger source | | | | | Not repeated on Dec 17. | Wait for indexing. Reject unmapped text. |
| `artifact_put` / `artifact_get` SHA-256 round trip and expiry | | | | | Not repeated on Dec 17. | Keep a local immutable copy. |
| Trace reference on the saved conversation | Meko free tier | 2026-12-17 | conversation tools | | The offline double records `meko-session:{conversation_id}`. A portal trace requires a live run that added a conversation message. | Record conversation, agent, run, and timestamp. Portal lookup is manual. |
| `memory_promote`, `selflearning_status` or `selflearning_verify` permissions | | | | | Not repeated on Dec 17. Native promotion was not used. | Reviewed rule in `ct-learnings`. CareTrace activates R1 only after approval and read-back. |

## Quota

Settings > Usage on Dec 17, 2026, free tier:

| Meter | Used |
| --- | --- |
| Datapacks | 1/10 |
| Conversation turns | 0/1.0K |
| Workbench tokens | 0/10M |
| Total KB file storage | 0 B/100 MB |
| Memory searches | 1/1.0K |
| KB searches | 0/1.0K |
| Memory adds | 1/10K |

`pytest`, `python -m eval.run --suite final --offline`, and `python -m app demo --fresh` use the local double and do not spend this quota. `python -m app smoke --live` and `python -m eval.run --suite final --live` do. The eval preflight and the measured Meko count keep a 20% rehearsal reserve under the 1,000-call cap (800 usable). LLM calls are reported separately.
