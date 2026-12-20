# CareTrace v7

[WorkbenchLM walkthrough and prompts](docs/workbench/README.md) · [Verification and usage](docs/verification/README.md)

Open WorkbenchLM in the reviewer navigation for two copyable prompts. The v7 demo publishes two compact evidence files from the ledger. Each completed correction and each verified R1 rejection has its own summary. Select Local evidence to inspect the generated text. The original conversation history is preserved. Run `python -m app.ops.workbench` once on a new deployment to publish the two guides. This uses the configured Meka key and existing datapacks. The current demo packs already have both guides. Keep credentials in a local .env file.

Synthetic data only. Not for clinical use.

CareTrace is a ContextCon Theme 06 prototype. When a shared fact is overturned, it finds the drafts that depended on that fact, prepares revised versions, and leaves delivered work for a person to close.

The ledger is local PostgreSQL. On the free-tier Meko account checked Dec 17, 2026, `meko_default_datapack` returned an empty YSQL connection string, an empty username, and an empty universe id, and no `amp_*` tools were exposed. Meko is used for memory, conversations, knowledge, artifacts, and traces. Facts, edges, and recall jobs stay in Postgres. Details are in `docs/meko-spike.md`.

## Interactive recall

Run `python -m app demo --fresh --interactive`. Open **Dependency view** and select **Refresh affected agents** to rebuild the affected drafts while preserving the independent payer output. The shared revision is the local case clock. See [the walkthrough](docs/rehearsal.md#interactive-revision-check).

## Start here

See [the rehearsal guide](docs/rehearsal.md) for the verified handoff, the two demo modes and remaining limitations. Use an empty synthetic database for each independent rehearsal. Keep the app on loopback. Roles are selectable for a demonstration and provide no user authentication.

## Setup

Python 3.12 and PostgreSQL 14 or newer. Migrations use real constraints and a `WITH RECURSIVE` query, so the tests run against Postgres rather than a lookalike.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Create a database and a test database. Use a dedicated test database ending in `_test`. The tests create disposable schemas and require schema creation privileges.

```bash
sudo -u postgres psql -c "CREATE ROLE caretrace LOGIN PASSWORD 'caretrace' CREATEDB"
sudo -u postgres createdb -O caretrace caretrace
sudo -u postgres createdb -O caretrace caretrace_test
cp .env.example .env
```

Put the URL in `.env`. Leave `MEKO_API_KEY` and `OPENAI_API_KEY` empty unless you are running a live probe.

```text
DATABASE_URL=postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace
TEST_DATABASE_URL=postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace_test
```

The password above is the local development role only.

## Commands

```bash
python -m app doctor
python -m app demo --fresh
python -m pytest -q
python -m app smoke --live
python -m eval.run --suite final --offline
python -m eval.run --suite final --live
```

`python -m app doctor` checks the database, the allowed datapacks, the demo time zone, and Meko reachability. It prints host, database, and user. It does not print keys or passwords.

`python -m app demo --fresh` migrates the database in `DATABASE_URL`, inserts one new synthetic run, and serves the reviewer workspace at `http://127.0.0.1:8000`. It does not delete existing rows. The demo model and the demo Meko client are offline, so this command does not spend portal quota. The trace reference in that workspace is `meko-session:{id}`. A thread shows in the Meko portal conversation list after `conversation_add_message`, which live agent runs and `smoke --live` perform. Memory-only writes stay on the Memories tab.

`python -m pytest -q` is offline. Export `TEST_DATABASE_URL` first. Export a dedicated test URL ending in `_test` in the shell. The test fixture does not read .env.

`python -m app smoke --live` runs the Meko spike in a disposable synthetic datapack: memory write and search, conversation create, add, and get, knowledge upload and search, an artifact SHA-256 round trip, and the trace reference returned with the conversation. It exits if no API key is configured. Quota that the public API does not expose is read in the Meko portal under Settings > Usage.

`python -m eval.run --suite final --offline` runs arms Isolated, Shared Meko, Recency, and CareTrace, plus a null replay and the stale-fact probes, on the local doubles. It writes `eval/results/final.csv` and `eval/results/final-summary.md`. Held-out H1–H4 are a separate section. The preflight Meko estimate must fit in 800 calls (1,000 cap, 20% rehearsal reserve). Measured Meko calls use that same ceiling. `llm_calls`, `meko_calls`, and `mode` are in the CSV and the summary.

`python -m eval.run --suite final --live` runs the same suite against the configured Meko client. Set `MEKO_API_KEY` and the three distinct datapack IDs in .env first. When `CARETRACE_LLM=openai`, set `OPENAI_API_KEY` as well. If a required value is missing, the command exits before it calls Meko or OpenAI. Each arm opens its own client, and agent turns call `conversation_add_message`. This command spends portal quota.

## Live keys

Put `MEKO_API_KEY` and `OPENAI_API_KEY` in `.env` on the machine that should call the providers. Then:

```bash
python -m app doctor
python -m app smoke --live
```

`python -m app demo --fresh --live` opts into Meko using the same configured packs. `CARETRACE_LLM=openai` selects the OpenAI adapter for an agent run and for the live demo and `python -m eval.run --suite final --live`. Pytest, `python -m eval.run --suite final --offline`, and `demo --fresh` keep the deterministic double regardless of that value.

## Layout

```text
app/api/        FastAPI contracts and the session
app/context/    Meko HTTP client, offline double, access broker
app/core/       migrations, bitemporal facts, recall, recovery, D8 rules
app/agents/     intake, reconciliation, call preparation, prior authorization
app/ui/         Jinja workspace, SVG graph, review queue
app/ops/        doctor, live smoke, demo seed
db/migrations/  ledger tables, constraints, indexes
fixtures/       synthetic events and separate answer keys
tests/          offline pytest suite
eval/           four-arm runner and metric definitions
docs/           decisions and the Dec 17 Meko spike
```

## Synthetic data

Every fixture, prompt, and example in this repository is fictional. Do not load real patient records or employer material. The notice `Synthetic data only. Not for clinical use.` is on every workspace page and on every generated artifact.
