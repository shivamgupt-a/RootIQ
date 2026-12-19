"""Present the measurements without writing incident IDs, request bodies or responses."""

import csv
from html import escape
from statistics import median

from rootiq.diagnosis_report import STYLE


def table(headings, rows):
    headers = "".join(f"<th>{escape(label)}</th>" for label in headings)
    body = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in rows)
    return (
        f'<div class="scroll"><table><thead><tr>{headers}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def breakdown(row):
    """Group the round-robin samples by recording to explain the mixed workload."""
    cases = row["cases"]
    for i, case in enumerate(cases):
        times = row["latency_ns"][i :: len(cases)]
        yield (
            case["recording"],
            case["metrics"],
            case["samples"],
            case["diagnoses"],
            f"{case['request_bytes'] / 1024:,.1f}",
            f"{case['response_bytes'] / 1024:,.1f}",
            len(times),
            f"{median(times) / 1e6:,.2f}",
        )


def render(report):
    env = report["environment"]
    results = report["results"]
    summary, details = [], []
    maximum = max(r["p95_ms"] for r in results)
    for r in results:
        name = escape(r["profile"])
        endpoint = escape(r["endpoint"])
        width = 100 * r["p95_ms"] / maximum
        summary.append(
            (
                name,
                endpoint,
                r["requests"],
                f"{r['p50_ms']:,.2f}",
                f'<b>{r["p95_ms"]:,.2f}</b><div class="bar" style="width:{width:.2f}%"></div>',
                f"{r['requests_per_s']:.2f}",
                f"{r['cpu_one_core_pct']:.1f}",
                f"{r['peak_mib']:.1f}",
            )
        )
        labels = (
            "Input",
            "Metrics",
            "Samples",
            "Diagnoses",
            "In KiB",
            "Out KiB",
            "Calls",
            "p50 ms",
        )
        opened = " open" if len(r["cases"]) > 1 else ""
        details.append(
            f"<details{opened}><summary>{name} · POST /v1/{endpoint}</summary>"
            + table(labels, breakdown(r))
            + "</details>"
        )
    headers = ("Workload", "Endpoint", "Calls", "p50 ms", "p95 ms", "Calls/s", "CPU %", "Peak MiB")
    total = sum(r["requests"] for r in results)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>API performance · RootIQ</title><style>{STYLE}
.bar{{height:5px;background:#148375;margin:4px 0 0 auto;border-radius:5px}}
td:nth-child(5){{min-width:115px}}
details{{margin:12px 0}}summary{{font-weight:650;cursor:pointer;color:#006a5f;padding:6px 0}}
</style></head><body>
<header><nav><strong>Root<span>IQ</span></strong><a href="samples.csv">Request timings</a>
<a href="measurements.json">Raw measurements</a></nav></header>
<main><p class="eyebrow">Loopback HTTP · One client · One server worker</p>
<h1>API performance and resource use</h1>
<article class="lead"><h3>{total:,} timed requests across {len(results)} runs</h3>
<p>Diagnosis receives a known onset. Replay finds alerts and computes all completed
diagnoses in each recording. Each response matched its warmup response.</p>
<p class="note">{escape(env["cpu"])} · {env["logical_cpus"]} logical CPUs ·
{escape(env["platform"])} · Python {escape(env["python"])} · {escape(env["started_utc"])}</p>
</article>
<h2>Latency and throughput</h2>
<p>Workloads show metrics × samples per metric at 1 Hz or a rotation of development inputs.
Bars compare 95th percentile response times on a common scale.</p>
{table(headers, summary)}
<p class="note">Warm requests only. CPU is server process time divided by elapsed time,
where 100% is one logical CPU. Peak memory covers the whole server process, including startup
and warmup. Throughput reflects serial requests. These timings exclude telemetry collection.</p>
<h2>Cost by recording</h2><p>Compare diagnosis counts and payload sizes to see why
similar inputs can take different amounts of time.</p>
{"".join(details)}
<footer>Local benchmark · Repeated inputs · No concurrency or production capacity claim</footer>
</main></body></html>"""


def write(report, output):
    with (output / "samples.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["profile", "endpoint", "request", "recording", "latency_ns"])
        for r in report["results"]:
            for i, elapsed in enumerate(r["latency_ns"]):
                writer.writerow(
                    [r["profile"], r["endpoint"], i + 1, i % len(r["cases"]) + 1, elapsed]
                )
    (output / "index.html").write_text(render(report), encoding="utf-8")
