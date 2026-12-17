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

Answer keys were written from the scenario design, not by querying the recall edges. `fixtures/checksums.sha256` covers every fixture file except itself. Changing an answer key requires updating that manifest on purpose. Held-out H1–H4 use the same general policy as the development scenarios. D5/D8 records and their answer key are frozen here. The `rules` and `rule_incidents` tables were created in Pass 1. Pass 2 runs the approval workflow on top of them.

## Pass 2

The HTTP session is a local cookie or the `X-CareTrace-Role`, `X-CareTrace-Subject`, and `X-CareTrace-Assigned` headers. It is not an identity provider. The workspace defaults to reviewer `maria` assigned to the cases in the local database until a role button is used.

Routes commit before the connection closes, including a logged 403, so a denial audit survives the response. Source intake is idempotent on `event_key`. Replay is idempotent on the caller's key and returns 409 when the case revision moved. A review disposition that changes content requires the session subject to own the item. Rule approval stores the reviewer and the confirmation. It does not activate the rule. Activation is a later read-back from `ct-learnings`.

The published rule payload is an allowlist: rule id, version, template, when (`status`, `stop_date`), action, and scope. Extra keys, identifiers, free text, report references, and patient values are rejected. The evaluator is a fixed check. It does not run generated code. A memory hit whose ledger row is not `active` is rejected, including after revocation.

`demo --fresh` applies migrations and inserts a new synthetic run id. It does not delete existing rows. The demo model and the demo Meko client are the offline doubles, so opening the workspace does not spend portal quota. A trace that should appear in the Meko portal conversation list comes from `python -m app smoke --live` or a live agent run, both of which call `conversation_add_message`.

`python -m eval.run --suite final --offline` uses the local doubles. `python -m eval.run --suite final --live` uses `build_llm()` and `build_meko()` after `DATABASE_URL`, `MEKO_API_KEY`, and, when `CARETRACE_LLM=openai`, `OPENAI_API_KEY` are present. A missing value exits before a provider call. Each live arm opens its own Meko client, and agent turns call `conversation_add_message`. Arm B is a newest-receipt read over the same ledger. It does not rewrite facts. The preflight Meko estimate, and the measured Meko count, have to fit in 800 calls, which is the 1,000 free-tier cap minus a 20% rehearsal reserve. LLM calls are reported separately. Held-out H1–H4 are written in their own section of the summary.
