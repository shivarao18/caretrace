# Fixtures

Synthetic data only. Not for clinical use.

Each scenario file is an input. The matching `expected.json` is an answer key written from the design, not from a query of the recall edges. `checksums.sha256` lists every file in this directory except itself.

Held-out H1–H4 use values and wording that the development scenarios do not. If a held-out case forces a code change, move it into the development set and replace it before a scored run.

D5 and D8 are five separate records and one answer key. The approval workflow that consumes them is Build Pass 2.
