# Comparing RootIQ with N-Sigma and BARO

**RootIQ ranked the injected service first in 25 of 30 automatic replays
on Sock Shop.** N-Sigma reached 13 with the same raw inputs and 20 with
RCAEval preprocessing. The ordering changed on Online Boutique with a known
onset, where filtered N-Sigma led RootIQ 27 to 22. These are measured
results of the [local experiment](../scripts/run_published_benchmark.py).

## Scope and sources

The [protocol](../configs/published_benchmark_v1.json) was frozen before
acquiring the 30 RE3 Sock Shop recordings. They cover nine service and
fault combinations with three or four repetitions each. The other 30 cases
are the ten previously inspected [Online Boutique scenarios](independent_replay.md).
Their full event histories had to match the saved independent replay.
All 60 cases had recognized metric columns and no columns were excluded
by the shared input schema.

The [RCAEval paper](https://arxiv.org/abs/2412.17015) describes the benchmark.
We implemented the metric ranking steps of the [RCAEval 1.0.0 release](https://zenodo.org/records/15117188)
with the existing scikit-learn dependency.

| Scorer | How each metric is scored |
| --- | --- |
| [RootIQ](diagnosis.md) | Absolute median change relative to a robust reference threshold. Shifts within threshold get zero. |
| [N-Sigma](https://github.com/phamquiluan/RCAEval/blob/1.0.0/RCAEval/e2e/__init__.py) | Fit StandardScaler on the reference window. Take the maximum signed standardized value in the comparison window. |
| [BARO ranking](https://github.com/phamquiluan/RCAEval/blob/1.0.0/RCAEval/e2e/baro.py) | Fit RobustScaler on the reference window. Take the maximum signed transformed value in the comparison window. |

The [BARO paper](https://arxiv.org/abs/2405.09330) describes an end-to-end
system including change-point detection. Here all methods receive the same
split point. The comparison measures **service ranking**. It cannot establish
which complete pipeline detects faults best. The maximum is signed in the
pinned benchmark code. A large negative sample alone cannot win by magnitude.

### What was standardized

1. **Automatic.** Score all 357 completed diagnoses from the original
   detector. Each scorer sees only the prefix available when the diagnosis
   closes. Persist the full batch before supplying the known-onset schedule.
   For each recording choose the first alert with 30 seconds of entirely
   post-injection support and confirmation within 180 seconds. No later
   result can replace a bad first match.
2. **Known onset.** In a separate pass, use the catalog injection time for
   every method. Only after both batches are recorded does the evaluator join
   service labels and calculate ranks.
3. **Coverage.** Compare the three minutes immediately before onset with
   the next three minutes. Each interval includes its left endpoint and
   excludes its right endpoint. Require 120 observed values per side for
   each metric. Do not fill gaps.
4. **Preprocessing.** The primary comparison uses the same metric inventory
   and recorded units. The two filtered variants additionally apply
   [RCAEval’s dataset preprocessing](https://github.com/phamquiluan/RCAEval/blob/1.0.0/RCAEval/io/time_series.py)
   to the baselines. Drop constant columns on each side, intersect the
   remaining columns and divide memory readings by one million. A constant
   series that jumps to another constant level can disappear entirely.
5. **Service ranks.** Use each service’s highest eligible metric score.
   Only positive scores receive ranks. Ties take the last occupied position.
   This shared service-level rule, coverage gate and the common detector are
   local adaptations. The scorer implementations are in
   [published.py](../src/rootiq/evaluation/published.py).
6. **Denominator.** Each row below covers all 30 recordings. A missed
   incident, pending diagnosis, abstention or unranked root earns zero.
   Mean reciprocal rank (MRR) averages 1/rank with those zeros included.
   Scores from different methods are never compared directly.

## Automatic replay

| Application | Scorer | Top 1 | Top 3 | Top 5 | MRR |
| --- | --- | ---: | ---: | ---: | ---: |
| Sock Shop | **RootIQ** | **25** | 30 | 30 | 0.917 |
| Sock Shop | N-Sigma | 13 | 28 | 30 | 0.650 |
| Sock Shop | BARO | 3 | 18 | 30 | 0.382 |
| Sock Shop | N-Sigma filtered | 20 | 30 | 30 | 0.828 |
| Sock Shop | BARO filtered | 13 | 30 | 30 | 0.717 |
| Online Boutique | **RootIQ** | **19** | 25 | 26 | 0.719 |
| Online Boutique | N-Sigma | 9 | 23 | 25 | 0.539 |
| Online Boutique | BARO | 9 | 25 | 25 | 0.545 |
| Online Boutique | N-Sigma filtered | 18 | 22 | 24 | 0.679 |
| Online Boutique | BARO filtered | 15 | 22 | 23 | 0.621 |

All 30 Sock Shop recordings received matched diagnoses. The three misses on
Online Boutique count against every scorer. RootIQ also abstained on one
matched Online Boutique incident and had two first-place ties.

**Where did the advantage come from?** On Sock Shop, RootIQ alone achieved
first place in nine cases against filtered N-Sigma, while filtered N-Sigma
alone won four. The result depended on which service failed.

| Injected Sock Shop service | RootIQ first | Filtered N-Sigma first |
| --- | ---: | ---: |
| Carts | 11/12 | 3/12 |
| Front end | 8/9 | 8/9 |
| Orders | 6/9 | 9/9 |

Online Boutique was closer. Four first-place hits favored RootIQ alone and
three favored filtered N-Sigma alone. RootIQ missed first place in all six
cart and currency cases. Repetitions within a scenario are related, so a
one-case lead is weak evidence for changing the production ranking rule.

## Known onset

| Application | Scorer | Top 1 | Top 3 | Top 5 | MRR |
| --- | --- | ---: | ---: | ---: | ---: |
| Sock Shop | **RootIQ** | **29** | 30 | 30 | 0.983 |
| Sock Shop | N-Sigma | 11 | 29 | 30 | 0.647 |
| Sock Shop | BARO | 3 | 15 | 29 | 0.374 |
| Sock Shop | N-Sigma filtered | 23 | 30 | 30 | 0.883 |
| Sock Shop | BARO filtered | 10 | 30 | 30 | 0.656 |
| Online Boutique | RootIQ | 22 | 29 | 30 | 0.825 |
| Online Boutique | N-Sigma | 15 | 29 | 29 | 0.726 |
| Online Boutique | BARO | 10 | 27 | 28 | 0.606 |
| Online Boutique | **N-Sigma filtered** | **27** | 29 | 29 | 0.926 |
| Online Boutique | BARO filtered | 15 | 25 | 26 | 0.691 |

Keep the current scorer unchanged. Examine the missed services using
development examples before designing a new method. Both RE3 cohorts are
now inspected, so future changes need fresh independent evidence.

## Reproduce

The [completed Online Boutique replay](independent_replay.md#reproduce-and-verify) and
project environment are prerequisites. Run from RootIQ. For a first run
on a separate checkout, freeze before downloading Sock Shop telemetry.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_published_benchmark.py --freeze
.\scripts\download_independent_replay.ps1 -Benchmark
.\.venv\Scripts\python.exe -B scripts/run_published_benchmark.py
```

For a completed experiment, recompute offline and compare the existing
input bindings, predictions, results and five report files without replacing
them. Open the report after verification succeeds.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_published_benchmark.py --verify-only
Start-Process ".\reports\generated\published_benchmark\index.html"
```

The ignored private directory `data/private/splits/published_benchmark_v1/`
stores opaque IDs and the prediction batches. The local report folder
contains `index.html`, `summary.json`, `overall.csv`, `scenarios.csv` and
`incidents.csv`. The [regression tests](../tests/test_published_benchmark.py)
run on synthetic data without network access.
