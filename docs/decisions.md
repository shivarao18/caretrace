# Decisions

Synthetic data only. Not for clinical use.

These are the Build Pass 1 choices. The product proposal and the implementation plan remain the source of the scenarios.

## Ledger host

The ledger is PostgreSQL, reached through `DATABASE_URL`. That can be local Postgres or a Meko AMP Postgres URL. Meko is used for memory, conversations, knowledge, artifacts, and traces. It is not the system of record for facts, edges, or recall jobs. `python -m app doctor` reports which database it reached, without the password.

## Time

Stored timestamps are `timestamptz` and the session time zone is UTC. The labeled demo zone is `America/New_York`. Fixture clocks use explicit offsets. A bitemporal read uses `effective_from <= T < effective_to` and `known_from <= K < known_to`. A missing end is infinity.

Facts are not rewritten in place. Closing a knowledge interval sets `known_to` and inserts the next version. Historical queries keep seeing the row that was current at K.

## Conflict policy

`assertion_kind` is how a source asks to be applied. A later receipt time never settles a disagreement by itself.

| Kind | Effect |
| --- | --- |
| `state` or `claim` | Overlapping different values stay `unresolved`, including a later source. Different units set `unit_review` and stay unresolved even when the number matches. An open claim is clipped at the next known succession so an old late note cannot cover a later discharge stop. |
| `succession` | A later effective start ends the prior open interval. The earlier value stays true before that start. |
| `correction` | Requires `corrects_fact_key`. Closes the prior knowledge interval, writes a `superseded` row for the old value, and inserts the new active value with `replaces_id`. |
| `citation` | Stays `unresolved` until the cited source arrives. A cited source whose subject is not the case patient is `invalidated` and `suppressed` immediately, including when the mismatch is already known at intake. |

Mismatched patient content is quarantined. Recall and broker payloads do not include the other subject's identifier or the foreign body. Display names are not identity keys.

## Dependencies

Edges use `supplied`, `cited`, `produced`, `derived`, and `retrieved`. The impact query follows the first four with the recursive CTE in the implementation plan, scoped by `case_id` and `run_id`, after checking that the seed fact belongs to that case. `UNION` keeps one row per distinct path identity, and a repeated node on one path stops expansion. Search hits that never reached the model are `retrieved` and are not impacts. A cycle stops replay and leaves the recall in `needs_review`.

## Invalidation and recovery

One transaction locks the case, ignores a repeated `event_key`, invalidates the citing fact, freezes the affected artifact versions, inserts one recall item per artifact, and enqueues one recovery job. The case `revision` increments in that transaction. Publishing a draft with a stale expected revision raises 409 and writes nothing.

The worker leases the job, orders artifacts topologically (A1 before A2 before A3 before A4), and rebuilds each one from its saved manifest with invalidated facts removed and parent artifacts replaced by the revised version. The model id, prompt hash, and decoding settings stay fixed. New bytes are a new version. The original action state is kept: a delivered artifact stays delivered, and the new version is a draft. One owned follow-up is opened for a delivered item. An unaffected artifact is not in the recall, so its hash and version stay as they were. Transient model errors requeue twice and then hold the job.

## Access broker

Role to pack is fixed on the server:

| Role | Packs |
| --- | --- |
| Intake, Reconciliation, Call preparation | `ct-clinical`, approved `ct-learnings` |
| Prior authorization | `ct-payer` |
| Reviewer | assigned clinical case and approved learnings |

Any client datapack override is rejected before an MCP call. Payer responses contain only `case_alias`, `request_id`, `service_code`, and `status`. The alias is the case's opaque `public_alias`. Clinical snippets, notes, embeddings, links, and raw audit bodies are not copied. Cache keys include role, subject, and case revision. Meko text is untrusted until a document id maps to a ledger source; the broker reconstructs permitted text from the ledger.

The offline Meko double and the HTTP client implement the same operations. `pytest` uses the double. `python -m app smoke --live` uses `https://mcp.mekodata.ai/mcp` and `https://api.mekodata.ai/api/v1`.

## Model adapter

`app/agents/llm.py` defines the request and response. `OfflineLLM` is deterministic and reads only the manifest, so a removed invalid source changes the draft without a network call. `OpenAIAdapter` is the live provider. Decisions record `caretrace-fixed-v1`, the prompt hash, and temperature 0.

## Fixtures

Answer keys were written from the scenario design, not by querying the recall edges. `fixtures/checksums.sha256` covers every fixture file except itself. Changing an answer key requires updating that manifest on purpose. Held-out H1–H4 use the same general policy as the development scenarios. D5/D8 records and their answer key are frozen here; the approval and clean-session workflow is Pass 2. The `rules` and `rule_incidents` tables, and the broker's approved-rule read, are already in place.

## Deferred to Pass 2

HTTP routes other than `/health`, the SVG graph, reviewer actions, D8 publish and retrieval, the four-arm eval runner, and `demo --fresh`.
