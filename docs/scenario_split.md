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
| Training | 15 | 75 | 6 |
| Validation | 5 | 25 | 0 |
| Test | 5 | 25 | 0 |

A scenario is `(dataset, root-cause service, fault category)`. The inspected RE1-OB
catalogue has five services, five fault categories, and five repetitions for each
of its 25 scenarios. All five repetitions stay in the same partition. Any windows
later extracted from those incidents must inherit that partition.

The six previously inspected scenarios and all their repetitions are forced into
training. They account for 30 assigned training incidents, of which six currently
have telemetry prepared locally. The remaining training assignments are metadata
only. Validation/test telemetry has not been downloaded or opened.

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

## Next experiment

1. Acquire only assigned training telemetry and prepare blind copies.
2. Establish identical observation windows, candidate sets, and missing-data rules.
3. Compare statistical detection with Isolation Forest using training data.
4. Use validation for limited, recorded model/threshold selection.
5. Freeze the complete method and protocol before the final test run.
6. Report ranking, normal-period alert proxies, coverage, latency, and scenario-level uncertainty.

If per-incident past-reference adaptation is permitted during evaluation, declare
it explicitly and apply it identically to all methods. It must not use post-cutoff
observations or root-cause labels. Shared-run or duplicate-telemetry leakage checks
may need additional metadata once more telemetry is acquired.

## Learning task

Explain why randomly splitting timestamp rows leaks an incident across partitions.
Then explain why placing repetition 1 in training and repetition 2 of the same
service/fault experiment in test is weaker than holding out their whole scenario.
Finally, distinguish 75 assigned training incidents from six downloaded incidents
and from the number of incidents actually used in a model-fitting run.
