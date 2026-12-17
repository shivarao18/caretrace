# CareTrace v3

Synthetic data only. Not for clinical use.

CareTrace is a ContextCon Theme 06 prototype. When a shared fact is overturned, it finds the drafts that depended on that fact, prepares revised versions, and leaves delivered work for a person to close.

Build Pass 1 is the core: the Postgres ledger, the access broker, four typed agents, the D4 recall transaction, and the recovery worker. FastAPI review routes, the SVG graph, the D8 approval workflow, the four-arm eval runner, and `python -m app demo --fresh` are Build Pass 2.

## Setup

Python 3.12 and PostgreSQL 14 or newer. Migrations use real constraints and a `WITH RECURSIVE` query, so the tests run against Postgres rather than a lookalike.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Create a database and a test database. The test runner refuses a database whose name does not contain `test`.

```bash
sudo -u postgres psql -c "CREATE ROLE caretrace LOGIN PASSWORD 'caretrace' CREATEDB"
sudo -u postgres createdb -O caretrace caretrace
sudo -u postgres createdb -O caretrace caretrace_test
cp .env.example .env
```

Put the URL in `.env`. Leave `MEKO_API_KEY` and `OPENAI_API_KEY` empty unless you are running a live probe.

```text
DATABASE_URL=postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace
```

Apply migrations by starting the doctor check, or let pytest apply them to the test database:

```bash
export TEST_DATABASE_URL=postgresql://caretrace:caretrace@127.0.0.1:5432/caretrace_test
python -m app doctor
python -m pytest -q
```

`python -m app doctor` checks the database, the allowed datapacks, the demo time zone, and Meko reachability. It prints host, database, and user. It does not print keys or passwords.

`python -m app smoke --live` runs the Meko spike in a disposable synthetic datapack: memory write and search, conversation create, add, and get, knowledge upload and search, an artifact SHA-256 round trip, and the trace reference returned with the conversation. It exits if no API key is configured. Record the redacted result in `docs/meko-spike.md`. Quota that the public API does not expose is read in the Meko portal under Settings > Usage. The Free plan reference limits are 1,000 context searches, 1,000 memory searches, 1,000 knowledge searches, 10,000 memory adds, and 1,000 conversation turns.

## Layout

```text
app/api/        health check and reviewer response shapes
app/context/    Meko HTTP client, offline double, access broker
app/core/       migrations, bitemporal facts, recall, recovery
app/agents/     intake, reconciliation, call preparation, prior authorization
app/ui/         notice template; the graph module is Pass 2
db/migrations/  ledger tables, constraints, indexes
fixtures/       synthetic events and separate answer keys
tests/          offline pytest suite
eval/           metric definitions; the arm runner is Pass 2
docs/           decisions and the Meko spike template
```

## Synthetic data

Every fixture, prompt, and example in this repository is fictional. Do not load real patient records or employer material. The notice `Synthetic data only. Not for clinical use.` is part of the product copy and of every generated artifact.
