# CareTrace v5 verification

Synthetic data only. The portal walkthrough and copyable prompts are in [WorkbenchLM](../workbench/README.md).

## Verified results

- 77 Python tests passed with one Starlette dependency deprecation warning.
- Live evaluation e046f0e0fdf2 and offline evaluation b78e80ee23ac produced 73 matching metric rows each. All 23 CareTrace checks passed, including all four held-out scenarios. Stale exposure was 0/8 and dependency coverage was 4/4.
- The two synthetic reference guides completed indexing. Knowledge searches retrieved their content from the designated packs.
- Clinical run prefix 0bfb4dfc returned four revised conversations with versioned CareTrace titles, matching prose and artifact references. Each downloaded artifact matched its canonical bytes and SHA-256.
- Rule instance prefix b4445b16 returned three R1 events. The definition was searchable by CareTrace and R1. After the full live run, the approval notice was deferred until explicit publication to preserve local-only approval. The final build passed a fresh live rule experiment with zero event failures and a full offline evaluation. The live four-arm suite was not repeated after this timing change.

## Usage for this release

| Operation | Guides | Live suite | Readback | Rule recheck | Total |
|---|---:|---:|---:|---:|---:|
| artifact_get | 0 | 9 | 4 | 0 | 13 |
| artifact_put | 0 | 24 | 0 | 0 | 24 |
| conversation_add_message | 0 | 27 | 0 | 3 | 30 |
| conversation_create | 4 | 39 | 1 | 8 | 52 |
| conversation_get | 0 | 0 | 7 | 0 | 7 |
| knowledgebase_document_status | 4 | 0 | 0 | 0 | 4 |
| knowledgebase_search | 2 | 4 | 0 | 0 | 6 |
| knowledgebase_upload_document | 2 | 0 | 0 | 0 | 2 |
| memory_add | 0 | 1 | 0 | 1 | 2 |
| memory_search | 0 | 17 | 1 | 6 | 24 |
| **Total** | **12** | **121** | **13** | **18** | **164** |

Counts are MCP tool requests made during v5 work. The 30 message appends include three in the final rule recheck. Portal limits apply to separate categories. No additional packs were created. The current account balance is unknown. Budget roughly 32 tool calls and nine turns for a fresh demo through recovery, excluding rule publication, portal chat and additional reads.

Both suites used deterministic OfflineLLM drafting. The generated summaries use live to label Meka access. Their 13,000-token estimate is a fixed projection for 26 drafting operations, not measured Workbench consumption. No paid model calls were made. The checks verified underlying Meka data via the API. WorkbenchLM answers in the portal have not been tested against v5.

The evaluation ran once per arm. It does not cover D7 exchange, usability timing or clinical accuracy. The ledger is authoritative for current state. The guides are scenario references and lifecycle messages are historical observations.
