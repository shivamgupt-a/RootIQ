"""Render a portable EDA report and small, readable scientific figures."""

import base64
import html
from pathlib import Path

import numpy as np
import pandas as pd

from rootiq.data.schema import FAMILIES
from rootiq.eda.analysis import IncidentEDA


def _display_medians(frame, onset):
    """Keep each ten-second heatmap bin entirely on one side of the onset."""
    return frame.resample("10s", origin=onset, closed="left", label="left").median()


def render_figures(
    result: IncidentEDA, coverage: pd.DataFrame, known_source: str, output: Path
) -> dict[str, Path]:
    """Render only observed data; cache/backend configuration belongs to the caller."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 9,
            "axes.titlesize": 10,
            "axes.labelcolor": "#26394d",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "figure.facecolor": "white",
            "axes.grid": True,
            "grid.alpha": 0.18,
        }
    )
    output.mkdir(parents=True, exist_ok=True)
    figures = {}
    frame, stats = result.frame, result.statistics
    minutes = (frame.index - result.onset).total_seconds() / 60
    top = stats["standardized_median_change"].abs().dropna().nlargest(6).index.tolist()

    def save(name, fig):
        path = output / f"{name}.png"
        fig.savefig(path, dpi=145, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        figures[name] = path

    def timeline(ax, metric, *, label=True):
        ax.plot(minutes, frame[metric], color="#187d91", linewidth=0.65)
        ax.axvspan(-result.window_minutes, 0, color="#187d91", alpha=0.08)
        ax.axvspan(0, result.window_minutes, color="#ee8b49", alpha=0.12)
        ax.axvline(0, color="#bc453d", linestyle="--", linewidth=1)
        ax.set_title(metric, loc="left", fontweight="bold")
        ax.set_ylabel("Recorded units")
        if label:
            ax.set_xlabel("Minutes relative to injection")
        ax.ticklabel_format(axis="y", style="sci", scilimits=(-3, 4))

    focus = [f"{known_source}_{family}" for family in ("cpu", "mem", "latency")]
    other_latency = (
        stats.loc[
            stats.family.eq("latency") & ~stats.component.eq(known_source),
            "relative_median_change_percent",
        ]
        .abs()
        .nlargest(1)
        .index.tolist()
    )
    errors = stats.loc[stats.family.eq("error"), "full_zero_fraction"].nsmallest(1).index.tolist()
    focus = list(dict.fromkeys([*focus, *other_latency, "frontend_latency", *errors]))
    focus = [metric for metric in focus if metric in frame][:6]
    fig, axes = plt.subplots(3, 2, figsize=(14, 10), constrained_layout=True)
    for ax, metric in zip(axes.flat, focus, strict=False):
        timeline(ax, metric)
    for ax in list(axes.flat)[len(focus) :]:
        ax.set_visible(False)
    fig.suptitle(
        "Recorded incident: resource changes and application symptoms\n"
        f"Dashed line: known injection | shaded: matched {result.window_minutes}-minute windows",
        fontsize=14,
        fontweight="bold",
    )
    save("01_incident_overview", fig)

    ordered = stats.sort_values(["family", "component"]).index
    z = frame.astype(float).subtract(stats.pre_median).divide(stats.reference_scale)
    constant = stats.scale_policy.eq("constant_reference")
    for metric in stats.index[constant]:
        tolerance = 32 * np.finfo(float).eps * max(1, abs(stats.loc[metric, "pre_median"]))
        z[metric] = np.where(
            (frame[metric].astype(float) - stats.loc[metric, "pre_median"]).abs() <= tolerance,
            0.0,
            np.nan,
        )
    display = _display_medians(z, result.onset).loc[:, ordered]
    transformed = np.sign(display.to_numpy()) * np.log10(1 + np.abs(display.to_numpy()))
    x = (display.index - result.onset).total_seconds() / 60
    fig, ax = plt.subplots(figsize=(15, 13), constrained_layout=True)
    cmap = plt.get_cmap("RdBu_r").copy()
    cmap.set_bad("#dce1e6")
    image = ax.imshow(
        transformed.T,
        aspect="auto",
        origin="upper",
        cmap=cmap,
        vmin=-3,
        vmax=3,
        extent=(x.min(), x.max() + 10 / 60, len(ordered) - 0.5, -0.5),
        interpolation="nearest",
    )
    ax.set_yticks(range(len(ordered)), ordered, fontsize=8)
    ax.axvline(0, color="#111827", linestyle="--", linewidth=1)
    ax.set_xlabel("Minutes relative to injection; 10-second medians for display only")
    ax.set_title(
        f"All {len(stats)} metrics: signed deviations from the recent reference", fontsize=14
    )
    ax.grid(False)
    fig.colorbar(image, ax=ax, shrink=0.65, label="sign(z) × log10(1 + |z|), clipped at ±3")
    save("02_all_metric_deviations", fig)

    fig, axes = plt.subplots(2, 3, figsize=(14, 7), constrained_layout=True)
    for ax, metric in zip(axes.flat, top, strict=False):
        before, after = result.reference[metric].dropna(), result.comparison[metric].dropna()
        pooled = np.concatenate([before, after])
        log_latency = (
            stats.loc[metric, "family"] == "latency"
            and pooled.min() > 0
            and pooled.max() / pooled.min() > 8
        )
        edges = (
            np.geomspace(pooled.min(), pooled.max(), 31)
            if log_latency
            else np.histogram_bin_edges(pooled, bins=30)
        )
        ax.hist(before, bins=edges, color="#187d91", alpha=0.65, label="Before")
        ax.hist(after, bins=edges, color="#ee8b49", alpha=0.65, label="After")
        ax.axvline(before.median(), color="#187d91", linestyle="--", linewidth=1)
        ax.axvline(after.median(), color="#c96826", linestyle="--", linewidth=1)
        if log_latency:
            ax.set_xscale("log")
        ax.set_title(metric, loc="left")
        ax.set_xlabel("Recorded units (log scale)" if log_latency else "Recorded units")
        ax.set_ylabel("Recorded timestamps")
        ax.legend(fontsize=8)
    for ax in list(axes.flat)[len(top) :]:
        ax.set_visible(False)
    fig.suptitle("Matched-window distributions for the largest median shifts", fontsize=14)
    save("03_matched_distributions", fig)

    components = sorted(stats.component.unique())
    matrix = np.zeros((len(components), len(FAMILIES)))
    for i, component in enumerate(components):
        for j, family in enumerate(FAMILIES):
            found = stats.loc[stats.component.eq(component) & stats.family.eq(family)]
            observed = found.loc[~found.full_all_missing]
            if len(observed):
                matrix[i, j] = 1 if observed.full_constant.all() else 2
    fig, ax = plt.subplots(figsize=(10, 7), constrained_layout=True)
    ax.imshow(matrix, cmap=ListedColormap(["#e8edf1", "#f4c17b", "#8ccbd0"]), vmin=0, vmax=2)
    ax.set_xticks(range(len(FAMILIES)), FAMILIES)
    ax.set_yticks(range(len(components)), components)
    for i in range(len(components)):
        for j in range(len(FAMILIES)):
            ax.text(j, i, ["—", "C", "V"][int(matrix[i, j])], ha="center", va="center")
    ax.grid(False)
    ax.set_title(
        "Metric inventory: V = varying, C = constant, — = no observations\n"
        "Component identifiers include infrastructure; this is not a health map."
    )
    save("04_metric_inventory", fig)

    selected = stats["standardized_median_change"].abs().dropna().nlargest(10).index
    if not len(selected):
        selected = stats.index[:10]
    fig, axes = plt.subplots(1, 2, figsize=(16, 8), constrained_layout=True)
    for ax, period, title in zip(
        axes,
        ["reference_differences", "comparison_differences"],
        ["Before injection: first differences", "After injection: first differences"],
        strict=True,
    ):
        corr = result.correlations[period].loc[selected, selected]
        image = ax.imshow(corr, cmap="RdBu_r", vmin=-1, vmax=1)
        ax.set_xticks(range(len(selected)), selected, rotation=65, ha="right", fontsize=8)
        ax.set_yticks(range(len(selected)), selected, fontsize=8)
        ax.set_title(title)
        ax.grid(False)
    fig.colorbar(image, ax=axes, shrink=0.6, label="Spearman correlation")
    fig.suptitle(
        "Co-movement after differencing: association does not establish a dependency", fontsize=13
    )
    save("05_difference_correlations", fig)

    pivot = result.sensitivity.pivot(
        index="metric", columns="window_minutes", values="standardized_median_change"
    ).loc[top or selected.tolist()]
    transformed = np.sign(pivot) * np.log10(1 + pivot.abs())
    fig, ax = plt.subplots(figsize=(10, 5), constrained_layout=True)
    image = ax.imshow(transformed, aspect="auto", cmap="RdBu_r", vmin=-3, vmax=3)
    ax.set_yticks(range(len(pivot)), pivot.index)
    ax.set_xticks(range(len(pivot.columns)), [f"{n} minutes" for n in pivot.columns])
    for i in range(len(pivot)):
        for j in range(len(pivot.columns)):
            ax.text(
                j,
                i,
                f"{pivot.iloc[i, j]:.2f}" if pd.notna(pivot.iloc[i, j]) else "—",
                ha="center",
                va="center",
                color="white" if abs(transformed.iloc[i, j]) > 1.7 else "#142c42",
            )
    ax.grid(False)
    ax.set_title("Window sensitivity\nAnnotations: signed median change / reference scale")
    fig.colorbar(image, ax=ax, shrink=0.7, label="Signed log10 display transform; clipped at ±3")
    save("06_window_sensitivity", fig)

    fig, ax = plt.subplots(figsize=(12, 5), constrained_layout=True)
    positions = np.arange(len(coverage))
    for offset, column, label, color in [
        (-0.24, "catalogue_incidents", "Catalogue incidents", "#263e59"),
        (0, "incidents_with_logs", "With logs", "#187d91"),
        (0.24, "incidents_with_traces", "With traces", "#ee8b49"),
    ]:
        ax.bar(positions + offset, coverage[column], width=0.24, label=label, color=color)
    ax.set_xticks(positions, coverage.dataset)
    ax.set_ylabel("Cases in the metadata catalogue")
    ax.set_title("Benchmark context: only one incident's telemetry was analysed")
    ax.legend(loc="upper right", fontsize=8)
    save("07_benchmark_coverage", fig)

    for family in FAMILIES:
        names = stats.loc[stats.family.eq(family)].sort_values("component").index
        if names.empty:
            continue
        rows = (len(names) + 2) // 3
        fig, axes = plt.subplots(
            rows, 3, figsize=(15, rows * 2.6), squeeze=False, constrained_layout=True
        )
        for ax, metric in zip(axes.flat, names, strict=False):
            timeline(ax, metric, label=False)
        for ax in list(axes.flat)[len(names) :]:
            ax.set_visible(False)
        fig.suptitle(
            f"{family.upper()} family — every available series, original values", fontsize=14
        )
        fig.supxlabel("Minutes relative to injection; shaded intervals are the primary comparison")
        save(f"atlas_{family}", fig)
    return figures


def narrative(result: IncidentEDA) -> list[str]:
    """Generate measured descriptive findings, without assigning causal rankings."""
    stats = result.statistics
    shifts = stats.standardized_median_change.abs().dropna()
    top_metric = shifts.idxmax() if len(shifts) else None
    shift_description = "No metric had enough variation and coverage for a standardized shift."
    if top_metric is not None:
        top = stats.loc[top_metric]
        shift_description = (
            f"{top_metric} had the largest absolute standardized median shift. Its median "
            f"changed from {top.pre_median:.6g} to {top.post_median:.6g} in the matched "
            f"{result.window_minutes}-minute windows (raw difference {top.median_change:.6g})."
        )
    durations = ", ".join(str(n) for n in result.sensitivity.window_minutes.unique())
    constant_names = ", ".join(stats.index[stats.full_constant]) or "none"
    adjacent = stats.adjacent_equal_fraction.dropna()
    repeat_summary = (
        f"The median fraction of equal adjacent readings was {adjacent.median():.1%}. "
        "Consecutive measurements may reflect the same underlying update."
        if len(adjacent)
        else "No adjacent pairs of observed readings were available."
    )
    baseline_constant = stats.index[stats.scale_policy.eq("constant_reference")].tolist()
    error_names = stats.index[stats.family.eq("error")]
    pre_all = result.frame.loc[result.frame.index < result.onset, error_names]
    post_all = result.frame.loc[result.frame.index >= result.onset, error_names]
    findings = [
        f"The analysed incident contains {len(result.frame):,} timestamps and "
        f"{len(stats)} metrics. Missing measurements: {int(stats.full_missing_count.sum())}.",
        shift_description,
        f"Each available comparison window ({durations} minutes) uses its own reference scale.",
        f"Constant over the full recording: {constant_names}. "
        "Do not remove these features globally based on one development incident.",
        f"Constant or numerically constant in the recent reference: {len(baseline_constant)} "
        "metrics. Their standardized changes remain undefined; raw values are retained.",
        repeat_summary,
        f"{int(stats.reference_lag1_pearson.abs().ge(0.8).sum())} metrics have absolute "
        "lag-1 correlation at least 0.8 in the reference window. Independent-row tests "
        "would overstate the available evidence.",
        f"Across available error metrics, nonzero timestamp/metric cells occur "
        f"{int(pre_all.ne(0).where(pre_all.notna(), False).sum().sum())} times before and "
        f"{int(post_all.ne(0).where(post_all.notna(), False).sum().sum())} times at/after "
        "injection over the full recording.",
    ]
    latency = stats.loc[stats.family.eq("latency")].dropna(
        subset=["relative_median_change_percent"]
    )
    if len(latency):
        largest = latency.relative_median_change_percent.abs().idxmax()
        row = latency.loc[largest]
        findings.append(
            f"Largest latency median relative change is {largest}: "
            f"{row.relative_median_change_percent:+.2f}% in the primary windows. "
            "Temporal coincidence does not identify a propagation path; this case has no traces."
        )
        if pd.notna(row.get("bootstrap_delta_ci_low")):
            findings.append(
                f"For {largest}, the exploratory moving-block interval for the raw median "
                f"difference is [{row.bootstrap_delta_ci_low:.6g}, "
                f"{row.bootstrap_delta_ci_high:.6g}]. "
                + (
                    "It includes zero, so the direction of the latency change is uncertain."
                    if row.bootstrap_delta_ci_low <= 0 <= row.bootstrap_delta_ci_high
                    else "This is within-recording uncertainty, not evidence of causation."
                )
            )
    earliest = result.frame.loc[
        result.frame.index < result.frame.index.min() + pd.Timedelta("1min")
    ]
    if top_metric and top_metric.endswith("_cpu"):
        findings.append(
            f"The first recorded minute already contains a maximum {top_metric} value of "
            f"{earliest[top_metric].max():.6g}, before the labelled injection. "
            "Inspect initial transients and reference selection; the earliest unusual "
            "observation is not automatically the injected source."
        )
    return findings


def write_html_report(
    result: IncidentEDA,
    coverage: pd.DataFrame,
    provenance: dict,
    figures: dict[str, Path],
    output: Path,
    elapsed_seconds: float,
) -> Path:
    """Create a standalone HTML report with embedded PNGs and searchable metric table."""
    findings = narrative(result)
    stats = result.statistics
    top = stats.standardized_median_change.abs().dropna().nlargest(6).index

    def table(frame, **kwargs):
        return frame.to_html(border=0, float_format=lambda x: f"{x:.5g}", na_rep="—", **kwargs)

    def image(name, caption):
        data = base64.b64encode(figures[name].read_bytes()).decode("ascii")
        return (
            f'<figure><img src="data:image/png;base64,{data}" alt="{html.escape(caption)}">'
            f"<figcaption>{html.escape(caption)}</figcaption></figure>"
        )

    captions = {
        "01_incident_overview": "Full-resolution raw series. Units and aggregation semantics "
        "are not inferred from numeric magnitude. Injection time is known for this EDA.",
        "02_all_metric_deviations": "Reference scales use MAD, then IQR, then SD. "
        "Gray cells have undefined scaled values; constant-reference departures stay unscaled. "
        "Ten-second display medians can hide brief spikes; family atlases retain original rows.",
        "03_matched_distributions": "Descriptive distributions of autocorrelated observations. "
        "Dashed lines mark medians; wide-range positive latency uses a logarithmic x-axis. "
        "These counts are not independent experimental repetitions.",
        "04_metric_inventory": "Absence of a metric family is structural coverage, "
        "not a healthy score. "
        "Component suffix parsing is valid for this inspected schema, not a universal adapter.",
        "05_difference_correlations": "Pre/post and differenced views avoid attributing a shared "
        "injection step directly to a dependency. Gray/blank cells are undefined correlations.",
        "06_window_sensitivity": "A sensitivity analysis of effect descriptors, "
        "not a hyperparameter "
        "search or a measure of diagnostic accuracy.",
        "07_benchmark_coverage": "Counts come from the local case catalogue. "
        "This analysis uses measurements from one development incident.",
    }
    primary_columns = [
        "component",
        "family",
        "pre_median",
        "post_median",
        "median_change",
        "standardized_median_change",
        "scale_policy",
        "post_outside_reference_p01_p99_fraction",
        "adjacent_equal_fraction",
    ]
    intervals = stats.loc[
        top, ["median_change", "bootstrap_delta_ci_low", "bootstrap_delta_ci_high"]
    ]
    bullets = "".join(f"<li>{html.escape(item)}</li>" for item in findings)
    figure_content = "".join(image(name, captions[name]) for name in captions)
    atlas = "".join(
        f"<details><summary>{family.upper()} — all recorded series</summary>"
        + image(f"atlas_{family}", "Original recorded measurements; no smoothing or imputation.")
        + "</details>"
        for family in FAMILIES
        if f"atlas_{family}" in figures
    )
    source = html.escape(provenance["dataset_revision"])
    content = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RootIQ — Initial incident EDA</title><style>
body{font:16px/1.65 system-ui,sans-serif;color:#203349;background:#eef3f6;margin:0}
main{max-width:1250px;margin:28px auto;background:white;padding:32px;border-radius:12px}
h1,h2{line-height:1.25;color:#142c42}h1{font-size:32px}h2{margin-top:38px}
.tag{color:#187d91;font-weight:700}
.note{background:#f1f7f8;padding:16px;border-left:4px solid #187d91}
.cards{display:flex;gap:16px;flex-wrap:wrap}.card{background:#eef4f8;padding:15px;min-width:150px}
.card strong{font-size:25px;display:block}figure{margin:28px 0}img{width:100%;height:auto}
figcaption{font-size:13px;color:#526477}table{border-collapse:collapse;font-size:13px;width:100%}
th,td{padding:9px;border-bottom:1px solid #e1e8ee;text-align:right}th{background:#edf3f7}
th:first-child,td:first-child{text-align:left}.scroll{overflow-x:auto}
code{background:#edf3f7;padding:2px 5px}
li{margin:10px 0}details{margin:18px 0;border:1px solid #e1e8ee;padding:12px}summary{cursor:pointer}
input{padding:10px;width:min(500px,90%);margin:12px 0;border:1px solid #a9bdcc;border-radius:5px}
a{color:#126a80}@media(max-width:700px){main{margin:0;padding:18px}}
</style></head><body><main>"""
    content += (
        '<div class="tag">ROOTIQ / DEVELOPMENT DATA</div><h1>Initial incident EDA</h1>'
        "<p>A focused, reproducible investigation of one RE1 Online Boutique recording.</p>"
        '<div class="cards">'
        f'<div class="card"><strong>{len(result.frame):,}</strong>recorded timestamps</div>'
        f'<div class="card"><strong>{len(stats)}</strong>metric series</div>'
        '<div class="card"><strong>1</strong>development incident</div>'
        f'<div class="card"><strong>{elapsed_seconds:.2f}s</strong>'
        "analysis and figure generation</div></div>"
        '<p class="note">This report uses known injection time and is retrospective EDA. '
        "It contains no trained model, validated RCA score, causal graph, "
        "or benchmark accuracy.</p>"
        f"<p>Primary windows: {len(result.reference)} timestamps immediately before and "
        f"{len(result.comparison)} at/after injection, each {result.window_minutes} minutes. "
        f"Intervals are half-open. Full recording: {result.frame.index.min().isoformat()} to "
        f"{result.frame.index.max().isoformat()}. Dataset revision: <code>{source}</code>.</p>"
        f"<h2>Measured findings</h2><ul>{bullets}</ul>"
        "<h2>Plots and interpretation</h2>"
        + figure_content
        + f"<h2>Block-based uncertainty</h2><p>Raw median differences for {len(top)} metrics "
        f"selected by observed shift. {result.bootstrap_reps} moving-block draws, "
        f"{result.block_rows} recorded rows per block, seed {result.seed}. "
        "Intervals describe within-incident variation and are exploratory after metric selection. "
        "They are not confidence in a root cause or generalization across incidents.</p>"
        + '<div class="scroll">'
        + table(intervals)
        + "</div>"
        + "<h2>All metric comparisons</h2><p>Standardized changes are signed differences "
        "divided by a reference-only scale. Large values can reflect a quiet baseline. "
        "A zero baseline has undefined relative percentage change.</p>"
        '<input id="filter" placeholder="Filter by component or metric name" '
        'aria-label="Filter metrics">'
        '<div class="scroll">'
        + table(stats[primary_columns], table_id="metric-table")
        + "</div>"
        + "<h2>Complete raw-series atlas</h2>"
        + atlas
        + '<h2>Benchmark metadata context</h2><div class="scroll">'
        + table(coverage, index=False)
        + "</div><h2>Implementation decisions</h2><ul>"
        "<li>Preserve raw measurements and missingness. Do not normalize CPU or latency units "
        "until collector semantics are verified.</li>"
        "<li>Use pre-window robust reference scales. "
        "Treat zero-scale metrics as a separate case.</li>"
        "<li>Account for repeated observations and temporal dependence; split future evaluation by "
        "incident/scenario, not timestamp.</li>"
        "<li>Compare simple statistical baselines before fitting a multivariate detector.</li>"
        "<li>Test hypotheses across additional incidents before claiming failure propagation "
        "or diagnostic performance.</li></ul>"
        "<h2>Scope and limitations</h2><p>Only one labelled development incident was inspected. "
        "There are no logs or traces for this RE1 case. Component identifiers include "
        "infrastructure. No causal edges are inferred from correlation. "
        "The catalogue does not provide dense anomaly labels for every metric. "
        "Window lengths, bootstrap blocks, and excursion thresholds are exploratory choices. "
        "The ten-row, five-reference-scale excursion is an unvalidated descriptive heuristic; "
        "its confirmation time is not a measured production detection delay.</p>"
        "<h2>Reusable outputs</h2><p>CSV tables, correlation matrices, PNG figures, "
        "JSON findings, and provenance are saved beside this HTML report. "
        'Open <a href="tables/metric_statistics.csv">metric_statistics.csv</a>, '
        '<a href="tables/window_sensitivity.csv">window_sensitivity.csv</a>, or '
        '<a href="summary.json">summary.json</a>. Images are embedded, so the HTML '
        "remains readable when copied on its own.</p>"
        '<script>document.getElementById("filter").addEventListener("input",function(){'
        'const q=this.value.toLowerCase();document.querySelectorAll("#metric-table tbody tr")'
        ".forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(q));});</script>"
        "</main></body></html>"
    )
    destination = output / "index.html"
    destination.write_text(content, encoding="utf-8")
    return destination
