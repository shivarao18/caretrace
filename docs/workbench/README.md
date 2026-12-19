# CareTrace v5 in WorkbenchLM

Select the datapack in the WorkbenchLM header before opening a new chat. Asking about a different datapack can leave the current selection unchanged. These examples use synthetic records from the verified v5 evaluation. Use the run or rule prefix to separate repeated experiments.

## Clinical correction

Select **ct-clinical**. Look for the CareTrace titles ending in **0bfb4dfc**. The knowledge guide explains the scenario. The conversations provide evidence for this specific run.

> Use the CareTrace clinical guide and the conversations for run 0bfb4dfc only. Find A1-v2 through A4-v2. For each, cite its conversation title, the input removed or replaced, the disposition, and the first eight characters of its SHA-256 if available. Why did A5 stay outside the recall? Distinguish guide expectations from observed events. Flag missing evidence. Do not write or change records.

Check that the answer follows F1 to A1, then A2, A3 and A4. A4 was already delivered and requires reviewer follow-up. A5 uses independent eligibility information. Absence from clinical search alone cannot prove that A5 was unchanged. The evaluation checked its hash separately.

## Rule history

Select **ct-learnings** and open a new chat. The verified instance prefix is **b4445b16**.

> Find the CareTrace R1 version 1 definition for T2 intake. Explain both required conditions and the action. Cite the approved, active and revoked conversations for instance b4445b16. Separate historical evidence from current authorization. Omit personal metadata. Do not write or change records.

Expected outcome for this instance: approval, verified activation and then revocation. Stored definitions can outlive revocation. PostgreSQL determines authority. Approval stays local until explicit publication. If publishing an event fails, the local audit records the failure. Missing portal history cannot establish active status.

## If the assistant cannot find a record

Check the selected pack and search the exact title. Look beyond the first page. Older titles beginning with Synthetic predate v5. Knowledge search retrieves indexed passages. The original artifact bytes are a separate store and can be checked by hash through the CareTrace client. Never substitute guide text for evidence from a live run.

## Deployment

The two UTF-8 guides are synthetic and scoped separately. The optional command below publishes them using the existing pack mapping. Run it only when setting up new packs or replacing the guides. Wait for indexing to complete before searching.

    python -m app.ops.workbench

For a new live demo use the existing setup in the project README and run the command below. Use the new run prefix instead of the example prefix. Always keep real patient data out of these packs.

    python -m app demo --fresh --interactive --live

WorkbenchLM uses the Meko portal. CareTrace does not call a Workbench inference endpoint. CARETRACE_LLM=offline keeps drafting deterministic.
