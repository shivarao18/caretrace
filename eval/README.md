# Evaluation

Synthetic data only. Not for clinical use.

`eval/metrics.py` defines precision, coverage, and stale exposure. Empty denominators stay missing.

```bash
python -m eval.run --suite final --offline
```

The command writes `eval/results/final.csv` and `eval/results/final-summary.md`. Those files are generated and are not committed. Arm B reads the newest receipt and does not rewrite the ledger. The runner estimates calls before it starts and stops if the estimate exceeds 800, the free-tier cap of 1,000 minus a 20% rehearsal reserve. `--live` is refused.

Arms from the implementation plan:

| Arm | Information | Question |
| --- | --- | --- |
| I / Isolated | Original authorized documents only | What does sharing add? |
| A / Shared | Shared handoffs, no CareTrace correction | How does retrieval perform alone? |
| B / Recency | Latest assertion per concept | Does newest-write hide a late old fact? |
| C / CareTrace | Validated history, dependencies, correction, approved rules | Which errors remain after correction? |

Score structured fields against the frozen files in `fixtures/`. Do not compute the expected affected set from the same edges the recall engine traverses.
