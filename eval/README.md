# Evaluation

Synthetic data only. Not for clinical use.

Build Pass 1 freezes the metric definitions in `eval/metrics.py`. The four-arm runner (`python -m eval.run --suite final`), per-arm namespaces, and the results CSV are Build Pass 2.

Arms from the implementation plan:

| Arm | Information | Question |
| --- | --- | --- |
| I / Isolated | Original authorized documents only | What does sharing add? |
| A / Shared | Shared handoffs, no CareTrace correction | How does retrieval perform alone? |
| B / Recency | Latest assertion per concept | Does newest-write hide a late old fact? |
| C / CareTrace | Validated history, dependencies, correction, approved rules | Which errors remain after correction? |

Score structured fields against the frozen files in `fixtures/`. Do not compute the expected affected set from the same edges the recall engine traverses.
