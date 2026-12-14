# Frozen scenario split and evidence review

## Why this step comes before tuning

The six inspected development incidents show that severity ranking can identify
the injected service while also producing pre-injection alerts. The packet-loss
source ranks fourth. Those observations can guide training/validation experiments,
but they cannot be reused as evidence of unseen-test performance.

The saved baseline report and evidence tables were reviewed directly. Browser
preview was unavailable in this session, so no visual browser review is claimed.
No baseline settings or predictions were changed during split construction.

## Assignment

| Partition | Scenario groups | Catalogue incidents | Registered local telemetry |
| --- | ---: | ---: | ---: |
| Training | 15 | 75 | 75 |
| Validation | 5 | 25 | 0 |
| Test | 5 | 25 | 0 |

A scenario is `(dataset, root-cause service, fault category)`. The inspected RE1-OB
catalogue has five services, five fault categories, and five repetitions for each
of its 25 scenarios. All five repetitions stay in the same partition. Any windows
later extracted from those incidents must inherit that partition.

The six previously inspected scenarios and all their repetitions are forced into
training. The full training registry reuses the original six incident IDs and
adds 69 new blind copies. The validation and test partitions contain metadata only.

Every partition covers all five services and fault categories. Training contains
three scenarios per service and three per fault; validation/test each contain one.
Thus each held-out partition has five scenario groups, not 25 independent fault
scenarios for statistical inference.

## What is held out

Validation/test contain unseen service/fault combinations within the same
application. They do not hold out entire service categories or fault types.
This protocol does not measure cross-application, unseen-service, or unseen-fault
generalization. Other RCAEval datasets require their own declared protocols.

## Reproducibility

```powershell
.venv\Scripts\python.exe -B scripts/create_scenario_split.py
.venv\Scripts\python.exe -B scripts/create_scenario_split.py --verify-only
```

The algorithm considers balanced service/fault matchings and orders them using
SHA-256 keys with seed 42. It selects two disjoint matchings that avoid inspected
scenarios, assigning the remaining groups to training. It uses catalogue labels
only for grouping/balance; no measurements or model results affect assignment.

The algorithm is intentionally specific to the verified 5-by-5 RE1-OB grid.
Incomplete catalogues, duplicate cases, unknown exposure groups, and impossible
balance constraints fail explicitly rather than silently weakening the protocol.

Files:

- `configs/scenario_split.json`: versioned grouping, seed, and group-count contract.
- `data/private/splits/re1_ob_v1.json`: private case/scenario assignments and provenance.
- `data/private/splits/re1_ob_v1.json.sha256`: accidental-change detection.
- `reports/generated/scenario_split/index.html`: aggregate audit report.
- `reports/generated/scenario_split/summary.json`: counts and limitations.
- `src/rootiq/evaluation/splits.py`: assignment, freeze, validation, and training guard.

Rerunning verifies the same assignment and checksum. Changed inputs or a different
seed cannot overwrite the existing manifest. The checksum provides auditability,
not an operating-system security boundary. Deliberate protocol changes need a
separate version and a documented reason, not repeated reshuffling after results.

## Enforcement

`run_statistical_baseline.py` loads the frozen split and checks its input hashes
and revision before reading per-incident telemetry. Its development cases must all
be training members. Validation/test IDs, unknown cases, duplicate requests, and
changed split inputs fail closed.

Future training/window-generation code must use the same membership guard. A
separate, explicit evaluation entry point should access validation or test; a
training command must not silently filter out protected cases and continue.

Labels and original source names remain in private metadata. Inference receives
blind telemetry rather than this split manifest. Public audit files expose
aggregate counts without individual held-out case assignments.

## Training comparison

The acquisition script builds a training-only download list from the verified
split. It retrieves `metrics.parquet` at the pinned revision and takes injection
times from the hashed catalogue. Reruns skip completed transfers. The private ID
mapping survives interruptions, so a retry can reuse previously prepared files.
Preparation checks dimensions, time bounds, pre-injection row counts, blind
metadata and equality of every source and blind frame. The resulting private
registry records 225 hashes covering raw metrics, blind metrics and incident JSON.

The 75 incidents contain 158,475 timestamps. Seven have missing measurements
somewhere in the recording. All 75 raw file hashes are distinct. Catalogue
timestamps show no overlapping ten-minute experiment windows across partitions.
These checks cannot rule out every shared upstream experiment.

Both detectors fit each incident separately, using only its own four-minute
reference window. A one-minute pre-injection check and five-minute post-injection
diagnosis reset persistence independently. Each incident yields 47, 11 and 59
completed five-second bins respectively. The comparison masks a service's eligible
metrics together when a required value is missing. Unsupported and insufficient
reference features are excluded first. Both methods must have identical service
availability in every monitoring bin. Missing observations break persistence.

The statistical baseline ranks by the two strongest metric scores. The forest
uses one model per service with enough varying features, using 64 trees, seed 42
and one CPU worker. Reference medians and scales centre the inputs. A bin must
exceed the 95th percentile of that service's reference anomaly scores. The
strength is the anomaly score divided by this threshold. Changes in constant
features contribute a bounded signal of one. The forest takes the stronger
signal and requires three consecutive flagged service bins. It ranks by the
90th percentile of confirmed strength times the fraction of confirmed bins.
The statistical detector checks persistence per metric. Each method therefore
includes its own scoring and aggregation rules.

The runner saves label-free predictions before joining ground truth. Unsupported
roots receive zero credit. Ties use alphabetical service order. Four statistical
rankings had a tie for first place, including two where the root ranked first.
Both methods produced a positive diagnosis for every training incident.

The comparison measures processing time from window extraction through service
ranking. Each method includes the common reference preparation time and its own
monitoring binning. Input verification, file reads and report writing are excluded.
The runner verifies that both methods used identical monitoring values and
service availability. Runtime varies with hardware and other work on the CPU.

The statistical method ranked the injected service first in 53 cases and
Isolation Forest in 37. Both succeeded in 31 cases and both missed in 16.
The 21.3 percentage point difference had a paired 95% bootstrap interval of
4.0 to 38.7 points across these training scenarios. The bootstrap resamples 15
whole scenarios with replacement 5,000 times using seed 42, keeping each
scenario's five repetitions and both methods together. Each fault has only
three training scenarios. Generalization requires held-out evaluation.

The statistical method flagged 490 of 825 pre-injection bins across 64 checks.
Isolation Forest flagged 372 bins across 67 checks. A method can alert in more
incidents while spending fewer bins in an alert state. Adjacent bins are dependent,
and the dataset supplies no per-bin labels for natural background anomalies.

## Next experiment

Define a small candidate set, the alert budget and the selection rule before
accessing validation telemetry. Apply the same past-reference protocol to both
methods. Freeze the chosen method before the single final test run.

## Learning task

Explain why randomly splitting timestamp rows leaks an incident across partitions.
Then explain why placing repetition 1 in training and repetition 2 of the same
service/fault experiment in test is weaker than holding out their whole scenario.
Finally, explain how the original six development cases relate to the 75 training
incidents and why the comparison has 15 scenario groups.
