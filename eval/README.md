# Evaluation

Synthetic data only. Not for clinical use.

`eval/metrics.py` defines precision, coverage, and stale exposure. Empty denominators stay missing.

```bash
python -m eval.run --suite final --offline
python -m eval.run --suite final --live
```

Both commands write `eval/results/final.csv` and `eval/results/final-summary.md`. Those files are generated and are not committed. The CSV and the summary include `mode` (`offline` or `live`), `llm_calls`, and `meko_calls`. Arm B reads the newest receipt and does not rewrite the ledger.

`--offline` uses `OfflineLLM` and `InMemoryMeko`. It does not call Meko or OpenAI. `--live` checks `DATABASE_URL` and `MEKO_API_KEY` before any call, and also `OPENAI_API_KEY` when `CARETRACE_LLM=openai`. A missing value exits without opening a provider client. When the values are present, each arm gets its own Meko client. Run keys include the suite id and the arm, and each agent turn calls `conversation_add_message`.

The runner estimates Meko calls before it starts and stops if that estimate exceeds 800, the free-tier cap of 1,000 minus a 20% rehearsal reserve. Measured Meko calls are checked against the same ceiling during the run. LLM calls are counted and reported separately.

Arms from the implementation plan:

| Arm | Information | Question |
| --- | --- | --- |
| I / Isolated | Original authorized documents only | What does sharing add? |
| A / Shared | Shared handoffs, no CareTrace correction | How does retrieval perform alone? |
| B / Recency | Latest assertion per concept | Does newest-write hide a late old fact? |
| C / CareTrace | Validated history, dependencies, correction, approved rules | Which errors remain after correction? |

Score structured fields against the frozen files in `fixtures/`. Do not compute the expected affected set from the same edges the recall engine traverses.
