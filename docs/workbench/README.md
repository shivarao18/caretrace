# CareTrace v7 WorkbenchLM walkthrough

Open a case as Reviewer and select WorkbenchLM. Each card shows its datapack and the first eight characters of the identifier. Copy the prompt, open WorkbenchLM, select that datapack and start a new chat. The copy button does not send data.

A local demo uses verified cloud examples in the prompts. Expand **Local evidence** for the local ledger snapshot. In live mode the prompt switches to the current subject once its upload has been submitted. Meka indexing is asynchronous. If the example label is visible, the prompt still targets the example. Use the full filename to avoid combining different runs.

## Clinical · ct-clinical

> Find CareTrace-v7-clinical-36aae377-03ff-5917-b5e9-9985829a1262.txt in Knowledge. Use only that run. Trace the trigger through A1 to A4. Cite each disposition and first eight hash characters. Who must follow up? Give both A5 checks. Flag missing evidence.

Compare with [the exact clinical file](../verification/CareTrace-v7-clinical-36aae377-03ff-5917-b5e9-9985829a1262.txt). Require F1 removal, suspended approval, paused dispatch and reviewer follow-up on the original delivery. A5 needs both impact exclusion and the unchanged ID, version and hash. An empty search proves neither.

## Rule · ct-learnings

> Find CareTrace-v7-R1-0509c4e7-0b80-4f91-98d8-eeca1b617e1c.txt in Knowledge. Use its numbered events in order. Which T2 record fields must match? When was reuse authorized? State the final authorization and task count after rejection. Flag missing evidence.

Compare with [the exact rule file](../verification/CareTrace-v7-R1-0509c4e7-0b80-4f91-98d8-eeca1b617e1c.txt). Require approval, verified activation, revocation and then rejection with zero tasks. Stopped is a record condition. Rejected reuse leaves authorization revoked. The PostgreSQL ledger determines current authority.

## Generate a new pair

1. Configure three separate synthetic packs and a fresh demo database following the project README. Keep CARETRACE_LLM=offline. Run `python -m app demo --fresh --interactive --live`.
2. In Dependency view select **Refresh affected agents**. The D4 clinical file requires four verified replacements and an unchanged A5 snapshot. Payer fields and the A5 hash stay out of the clinical file.
3. In Review queue confirm approval, publish and check D + E, then revoke. In WorkbenchLM choose **Check rejected reuse**. The app evaluates a synthetic record and builds a numbered summary only when all four audit events are present for the same rule instance. Older v6 histories lack the new instance references.
4. If submission fails, retry from **Local evidence**. A provider outage cannot reverse a ledger decision. The original event conversations and v6 reference guides remain separate from v7 summaries. No manual upload is needed for the verified examples.

If WorkbenchLM cannot locate a file, use its full run or instance ID and ask for the corresponding Knowledge passage. Do not infer missing facts from the guide or combine instances.
