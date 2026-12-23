# RootIQ

**Root cause analysis for recorded microservice incidents**

RootIQ detects sustained changes in service metrics, ranks the services worth
investigating and shows the measurements behind each rank. Replay an incident
one second at a time to see when an alert first became possible and when there
was enough evidence to name a leading candidate.

[**Try the live demo**](https://rootiq-demo.shivamgupt002.chatgpt.site) · [Quickstart](#quickstart) · [Case study](docs/portfolio.md) · [Architecture](docs/architecture.md) · [API](docs/api.md) · [Documentation](docs/README.md)

![RootIQ dashboard showing checkout CPU rising, a confirmed alert at 04:30 and checkout ranked ahead of payment at 07:00](docs/assets/checkout-replay.png)

*In this synthetic incident, checkout CPU rises at 04:00. RootIQ raises an
alert at 04:30 and ranks checkout first at 07:00. Select E002 to inspect
the measurements behind that decision.*

## Quickstart

Open the [interactive replay](https://rootiq-demo.shivamgupt002.chatgpt.site) in a browser.
Rewind from **07:00** to **06:59** to see the alert before a ranking
was available. At **11:20**, a brief cart CPU spike leaves no qualifying
service. The demo uses synthetic data and runs entirely in your browser.

### Run the full stack locally

Run the dashboard and API with Docker Compose v2 and Linux containers.
The example uses synthetic telemetry and requires no dataset download.

```sh
git clone https://github.com/shivamgupt-a/RootIQ.git
cd RootIQ
docker compose up --build --wait
```

Open the [dashboard](http://127.0.0.1:8000/) or the
[interactive API](http://127.0.0.1:8000/docs).
Stop the stack with `docker compose down`.

- **Without Docker** — [Run locally with Python and Node.js](docs/README.md#windows-setup).
- **Without a server** — Download the `RootIQ-offline-demo` artifact from a
  [successful workflow run](https://github.com/shivamgupt-a/RootIQ/actions/workflows/ci.yml)
  when available, or [build the standalone HTML demo](docs/release.md#build-the-offline-demo).
  It includes the same two alerts as the public demo.

## How it works

1. **Detect a change.** Compare five-second metric medians with the preceding
   four minutes. Six consecutive shifts in the same direction can trigger an alert.
2. **Rank services.** Compare three minutes on either side of the estimated
   start. Each service receives the score of its strongest qualifying metric.
   If no metric qualifies, RootIQ abstains.
3. **Inspect the evidence.** Follow a rank to the medians, sample counts,
   threshold and trend. Use the dependency map to plan the next check.

The engine uses Python, NumPy and pandas. FastAPI serves the React and
TypeScript dashboard. The [ranking rule](docs/diagnosis.md) measures the
size of a change relative to baseline noise. A high score suggests where to
investigate and does not establish causation.

## Evaluation

On **60 RCAEval recordings with the fault start hidden**, RootIQ ranked the
injected service first in **25 of 30 Sock Shop** incidents and **19 of 30
Online Boutique** incidents.

| Dataset and application | Fault start | Ranked first | Ranked in top three |
| --- | --- | ---: | ---: |
| [RE3 · Sock Shop](docs/published_benchmark.md#automatic-replay) | Estimated | 25/30 | 30/30 |
| [RE3 · Online Boutique](docs/independent_replay.md) | Estimated | 19/30 | 25/30 |
| [RE2 · Online Boutique](docs/re2_test.md#held-out-results) | Supplied | 18/18 | 18/18 |
| [RE1 · Online Boutique](docs/scenario_split.md#final-test-evaluation) | Supplied | 19/25 | 25/25 |

Automatic replay counts missed incidents and abstentions in the denominator.
On RE3 Online Boutique, 27 of 30 incidents matched within 180 seconds. Among
matches, the median delay was 55 seconds to alert and 205 seconds to diagnosis.
All 30 recordings also had at least one alert before injection.

The known-start studies evaluate ranking separately from detection. They hold
out service and fault combinations within each dataset. The [benchmark](docs/published_benchmark.md)
compares N-Sigma and BARO rankings under the same alert timing. These results
describe historical replay. Live monitoring and automatic remediation are
outside the evaluated scope.

## Explore the project

| Goal | Resources |
| --- | --- |
| Analyze your own metrics | [API requests](docs/api.md#analyze-a-new-recording) · [Dashboard walkthrough](docs/dashboard.md) |
| Reproduce the research | [Experiment guide](docs/experiments.md) · [Dataset audit](docs/dataset_audit.md) · [Evaluation checks](docs/checkpoint.md) |
| Review engineering trade-offs | [Alert volume](docs/alert_study.md) · [Cooldown experiment](docs/checkpoint.md#cooldown-experiment) · [API performance](docs/performance.md) |
| Run tests and inspect the implementation | [Development setup](docs/README.md#run-the-tests) · [Python engine](src/rootiq/) · [Dashboard](dashboard/src/) · [CI workflow](.github/workflows/ci.yml) |

## Data and attribution

Experiments use the [RCAEval dataset](https://huggingface.co/datasets/phamquiluan/RCAEval).
See the [research paper](https://arxiv.org/abs/2412.17015) and
[reference implementation](https://github.com/phamquiluan/RCAEval).
Raw telemetry, private labels and generated reports stay outside Git.
