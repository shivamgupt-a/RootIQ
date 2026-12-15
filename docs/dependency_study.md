# Dependency and timing study

RootIQ uses the Online Boutique v0.8.0 deployment manifest as a topology
reference. The 16 directed edges describe configured calls from callers to
callees. Each edge carries its environment variable and source line.
[Online Boutique deployment manifest](https://github.com/GoogleCloudPlatform/microservices-demo/blob/v0.8.0/release/kubernetes-manifests.yaml).

RCAEval RE1-OB contains metric recordings. The graph is a deployment reference
for the application, and each recording's actual calls remain unknown. The
experiment matches component names exactly. For example, the reference manifest
calls the Redis service `redis-cart`, while some recordings contain `redis`.
Unmatched nodes remain eligible for severity ranking if they have measurements.
[RCAEval dataset card](https://huggingface.co/datasets/phamquiluan/RCAEval).

```mermaid
flowchart LR
    loadgenerator --> frontend
    frontend --> adservice
    frontend --> cartservice
    frontend --> checkoutservice
    frontend --> currencyservice
    frontend --> productcatalogservice
    frontend --> recommendationservice
    frontend --> shippingservice
    checkoutservice --> cartservice
    checkoutservice --> currencyservice
    checkoutservice --> emailservice
    checkoutservice --> paymentservice
    checkoutservice --> productcatalogservice
    checkoutservice --> shippingservice
    recommendationservice --> productcatalogservice
    cartservice --> rediscart[redis-cart]
```

## Ranking rule

Start from the statistical severity ranking. For each call, compare the
callee's first metric confirmation with the caller's first confirmed latency or
error metric. The edge supports the callee if that caller symptom follows the
callee's confirmation by a positive interval of up to 60 seconds. A tie within
one bin is ambiguous. Missing endpoints and unconfirmed signals give zero edge
support. The audit records the two metrics, confirmation times, lag and source
link for eligible pairs.

Edge support is 25% of the smaller of the callee's severity and the caller
symptom's metric score. A service receives only its largest such contribution,
so repeated supporting edges cannot compound the boost. The lag limit and weight
are initial heuristics. First confirmation depends on sampling, thresholds, and
persistence. The evidence shows when measurements support a plausible path.

## Development experiment

The same validation-selected statistical configuration feeds severity,
earliest confirmation and dependency timing rankings. The experiment uses only
the 75 assigned training incidents and the known-onset windows. It records blind
rankings before joining injected-service labels. Absent or zero-evidence roots
receive zero ranking credit.

Before scoring, the runner checks the actual detector settings against the
candidate in the frozen validation plan. When the final evaluation plan exists,
its saved checksum also binds the selected detector file. This check reads no
test telemetry. The [separate RE2 study](re2_evidence.md) compares reference
edges with recorded traces without changing the RE1 ranking.

```powershell
.\.venv\Scripts\python.exe -B scripts/run_dependency_study.py
```

The report is generated at `reports/generated/dependency_study/index.html`.
It includes the edge audit, aggregate metrics, and links to incident and
scenario results.

| Ranking | Injected service first | Injected service in top three | Mean reciprocal rank |
| --- | ---: | ---: | ---: |
| Severity | 52/75 | 67/75 | 0.798 |
| Earliest confirmation | 34/75 | 59/75 | 0.641 |
| Dependency and timing | 53/75 | 67/75 | 0.807 |

Both endpoints appeared in telemetry for 14 of 16 edges in each recording.
The two missing endpoints were `redis-cart` and `loadgenerator`. The rule found
timing support on 101 edge checks across 36 incidents. It improved the injected
service's rank in one incident and left its rank unchanged in the other 74.

In the changed disk-fault case, the injected `productcatalogservice` rose from
third to first. Its memory metric confirmed 15 seconds before
`checkoutservice_latency-90` along the configured checkout call. That edge
supplied the largest contribution to the catalogue service. This is a single
development example. Trace-backed topology and independent evaluation are
needed to measure how well the method transfers.
