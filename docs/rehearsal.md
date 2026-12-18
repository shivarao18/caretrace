# CareTrace rehearsal guide

Reviewed against GitHub main a05db66 on December 17, 2026. Synthetic data only. Keep this local. The selectable roles simulate access policies. They do not authenticate users.

## Before Grok expires

The Git history, fixtures, tests, prompts and application code are in the repository. No Grok subscription or xAI runtime is required by this build. Preserve any uncommitted work, screenshots of successful portal traces or redacted tool response examples that exist only in Grok. Keep keys and raw service logs out of the repository.

## First local run

Use Python 3.12 and a PostgreSQL instance with dedicated empty demo and test databases. The README includes database setup. In PowerShell, from the repository root, after creating those databases, run the following.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
$env:TEST_DATABASE_URL = "postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace_test"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m app demo --fresh
~~~

Set DATABASE_URL in .env for the separate demo database before starting the app. The test URL must use your own dedicated test role and database. The example assumes the local README credentials. The test suite uses a unique schema per session. Fixture bytes are pinned to LF across platforms.

Open http://127.0.0.1:8000 and inspect the timeline and dependency view. The default demo starts after replay. To pause after the late report arrives, use the interactive option below. No real message is dispatched.

## Interactive revision check

Run `python -m app demo --fresh --interactive` and open Dependency view. The report has arrived and the existing recall job is waiting. The shared revision is the local PostgreSQL case clock. Each smaller r-number identifies the case snapshot read by that specific execution. It is not a Meko-internal counter.

1. Look for three stale agents and four frozen outputs. Call preparation owns both A3 and A4. The payer read an older snapshot but A5 has no dependency on the disputed result.
2. Select Refresh affected agents. The reviewer starts the queued recovery job against the displayed case revision. The worker rebuilds A1 through A4 in dependency order. It keeps A5 at version 1.
3. Inspect A3 before and after, then open the review queue for A4. Refreshed means the affected draft was replaced. Human approval and follow-up remain separate.
4. If another reviewer already started the refresh or the revision changed, reload the dependency view. A held job or failed parent requires review. Start a fresh synthetic run to rehearse again.

Add `--live` only after configuring the packs below. The initial handoffs use the configured Meko client. Recovery uses the saved ledger manifests and the same model adapter. The original conversation reference belongs to the initial decision.

## Live rehearsal

1. Stop the offline app. Use a separate clean demo database. Fresh creates another case but preserves prior rules, including revoked ones. Never reuse an evaluation database for the recorded demo.
2. In the Meko portal, identify three separate synthetic datapacks for clinical, payer and approved process knowledge. Set MEKO_CLINICAL_ID, MEKO_PAYER_ID and MEKO_LEARNINGS_ID to their actual IDs, plus MEKO_API_KEY in .env. Verify the key has the necessary permissions. Do not put personal or employer data in these packs.
3. Set CARETRACE_LLM=offline initially to isolate the Meko transport. Run python -m app demo --fresh --live. This writes synthetic conversations and artifacts and consumes account quota. The banner identifies the model and Meko modes separately. For actual model-generated drafts set CARETRACE_LLM=openai, OPENAI_API_KEY and OPENAI_MODEL, then restart on a fresh database. Model usage may incur charges.
4. Check A3's original conversation against the portal. Confirm that the reconciliation agent fetched the intake artifact, and call preparation fetched the review by content hash. A meko-session reference is a conversation lookup aid. It is not proof of a provider trace. Record the timestamp, agent, input artifact hash and redacted portal evidence.
5. Switch to prior authorization. Try the restricted note and eligibility controls. Expect denial and a four-field eligibility response. Switch back to reviewer. Inspect A4 follow-up and the unaffected A5.
6. Open Review queue. Approve R1, then choose Publish and check D + E. Look for two distinct agent identifiers and the same verified rule memory. D should require date verification and E should pass. Missing retrieval is manual review, never a pass. If indexing is delayed, verify the portal before retrying. Publication retries can write another memory. Revoke only when done with this database.
7. Save a redacted recording under five minutes. Include an actual authorized portal retrieval and trace. Check that the video avoids displaying keys or any private portal data.

## What changed

- Original agent outputs now pass through Meko artifact storage. The next agent reads verified bytes using the ledger hash, case, run and role. A bad handoff or failed turn stops the run. Replay drafts still use the local ledger.
- The original UI ended at approval. Publication now checks the returned memory ID and canonical rule text. The fixed D8 evaluator uses those checks before applying R1.
- The CLI demo limits assignments to its seeded case. Payer sessions cannot open reviewer timeline, graph, queue or rule demonstration routes. Keep this unauthenticated demo off public networks.
- The null comparison reuses the original A1 manifest and intake prompt. The active-output check covers all four outputs and deliberately excludes historical differences. A5 checks the latest hash. The duplicate A1 probe now examines A3. Call caps are checked before the next counted operation.

## Remaining verification and claim limits

The December 18 revision ran 58 tests using Python 3.12, PostgreSQL 17 and offline or mock adapters. One Starlette/AnyIO deprecation warning was observed. No live Meko or OpenAI account was exercised. Verify the actual MCP response shapes, artifact bytes, memory indexing and model JSON before relying on a recording. The Meko API reference is at https://docs.mekodata.ai/reference/mcp-server/.

The December 18 adapter follows the supplied MCP definitions for conversation IDs and JSON metadata. Tool-specific response wrappers and memory indexing remain unverified. The application call counter excludes additional HTTP adapter setup calls such as standalone conversation creation.

The existing smoke command creates and then attempts to delete a new datapack. Free-tier allowance is cumulative. Check remaining capacity before using it. The demo reuses configured packs. The 800-operation evaluation guard is an application limit, not an account balance.

Treat the four-arm results as workflow checks. D4 enables the correction event only for C. This does not prove better model accuracy. Separate clients can share remote state. Eligibility and source facts are ledger projections. Search calls alone do not establish Meko knowledge grounding. Never describe the simulated results as clinical outcomes or claim the reviewer role switch is production access control.

Next engineering priority after live verification is a staged D4 screen that lets the presenter introduce the report and run recovery on camera. Then compare the same late evidence in every arm with the decision policy as the only variable.
