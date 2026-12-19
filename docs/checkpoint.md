# RootIQ project checkpoint

**Decision** · Keep the current statistical detector and metrics-only ranker.
The next research question is how often automatic replay finds the right
service soon enough to be useful, at what alert volume. The evidence for
ranking with a known onset is stronger than the evidence for finding that
onset independently.

## What the current system covers

| Area | Evidence reviewed | Decision |
| --- | --- | --- |
| Data and EDA | [Initial EDA](eda_workflow.md) uses one development incident. Dataset-wide counts describe the catalog. [RE2 training](re2_evidence.md) adds multimodal coverage checks. | Retain the distinction between catalog coverage and measured telemetry. |
| Splits | 125 RE1 and 90 RE2 recordings, 215 distinct IDs and metric file hashes. No service and fault combination crosses partitions within a dataset. | Keep both frozen splits. Two of six RE2 test combinations occurred in RE1 training. The studies share an application. |
| RE1 models | On [75 training cases](scenario_split.md#training-comparison), the statistical method ranked 53 roots first and Isolation Forest ranked 37 first. Both statistical settings scored 19/25 on the known-onset test. Selection reduced one-minute checks with alerts from 21 to 8. | Keep the selected statistical setting. Avoid fitting a forest in the API. |
| Graph, logs and traces | [RE2 validation](re2_validation.md#validation-results) compared eight methods. Metrics alone tied the best graph variant. [RE2 test](re2_test.md) reproduced 18/18 first-place hits across six scenarios with known onset. | Keep the experiments for comparison. The service map provides context. The deployed ranking uses metrics alone. |
| Explanations | All 217 service rows in the 18 generated diagnosis records matched the saved predictions. | Show measurements, uncertainty, ties and abstentions. A service rank cannot establish fault type or direction of propagation. |
| Automatic replay | [Nine development recordings](replay.md#measured-development-results) produced 59 alerts. Of 55 completed diagnoses, 36 ranked a service and 19 abstained. Four alerts lacked follow-up time. | Keep detection delay separate from diagnosis delay. The respective medians for matched events were 45 and 195 seconds. |
| Serving and UI | FastAPI supports submitted metrics and a local replay archive. The React UI already handles seeking, evidence and the dependency map. | Maintain one interactive dashboard. The standalone demo uses the same UI. A second Streamlit application would duplicate it. |
| Release | [Local release checks](release.md) exercised both API modes, the compiled dashboard and the portable demo. | Container startup, hosted CI status and a visual browser walkthrough still require verification. |

## Corrections made at this checkpoint

- The archive loader accepted negative counts, a mismatched protocol,
  missing completed diagnoses and rankings that contradicted the evidence.
  The reader and writer now share detector settings. Validation checks
  timing, trigger support, service ranks, ties and evidence links. Full
  verification against telemetry remains a separate operation.
- In 11 of 55 completed diagnoses a later alert had already arrived or
  arrived at the same second. Jumping to a diagnosis could leave the
  wrong alert selected. Playback now follows the event reached, with
  explicit handling for simultaneous events and manual selection.
- The offline verifier checks reuse across the six registries using
  the existing verified hashes. Identical file hashes detect exact copies.
  They cannot rule out every possible transformation of the same measurements.
- The console now reports **24 early alerts over 7,155 eligible seconds**,
  or **12.08 per eligible hour**. The short observation period and lack of
  exhaustive labels for unrelated events make this a development measure.
  The frozen ranking protocols, predictions and replay artifacts are unchanged.

## Next evaluation

1. Before inspecting additional recordings, record the data revision,
   service and fault groups, allowed metric families, missing-data rules,
   detector configuration and matching rule. Check compatibility using
   development data. Keep the 215 previously inspected recordings outside
   any new independent test.
2. Compare the current rule with one published baseline under identical
   input, timing and coverage conditions. The present comparisons use
   project implementations. A matched published benchmark remains open.
3. Run the detector with the injection schedule hidden. Save the entire
   event batch before joining labels. Match only the first alert with a
   fully post-injection support window within 180 seconds. Retain unmatched
   incidents in the denominator.
4. Report matched and missed incidents, early alerts per eligible hour,
   alert and diagnosis delay, pending cases, abstentions and the fraction
   of **all** incidents with the injected service first. Break results
   down by scenario so repetitions do not obscure failures.

Keep live ingestion, fault simulation, searchable incident memory and
learned graph models as research extensions. An independent replay test
would provide the evidence needed to prioritize those investments.

## Repeat the local audit

Run in PowerShell from RootIQ after [setup](../README.md#windows-setup)
and the [dashboard build](../README.md#run-the-dashboard). Only the last
two commands require the existing private experiment records.

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q
.\.venv\Scripts\python.exe -B -m ruff check .
.\.venv\Scripts\python.exe -B -m ruff format --check .
npm.cmd --prefix dashboard test
node --test tests/replay_player.test.cjs
.\.venv\Scripts\python.exe -B scripts/build_demo.py
node dashboard/tests/portable.mjs
.\.venv\Scripts\python.exe -B scripts/verify_evaluations.py
.\.venv\Scripts\python.exe -B scripts/run_replay.py --verify-only
```
