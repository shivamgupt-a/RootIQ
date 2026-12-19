"""Benchmark the analysis API on loopback with one client and fresh server processes."""

import argparse
import hashlib
import json
import math
import multiprocessing
import os
import platform
import socket
import statistics
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from http.client import HTTPConnection
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "reports/generated/performance"
SHAPES = ((8, 721), (40, 721), (80, 721), (80, 4201))
ENDPOINTS = ("diagnose", "replay")
SYNTHETIC_ID = "inc_" + "0" * 32


def synthetic(width, samples):
    """Keep eight services and one CPU shift fixed while adding metric families or rows."""
    families = (
        "cpu",
        "mem",
        "load",
        "socket",
        "diskio",
        "latency",
        "latency-50",
        "latency-90",
        "latency-95",
        "latency-99",
    )
    metrics = {}
    for i in range(width):
        name = f"svc{i % 8}_{families[i // 8]}"
        metrics[name] = [
            round((5 if i == 0 and t >= 240 else 1) + 0.02 * math.sin(t / 7 + i), 5)
            for t in range(samples)
        ]
    return {"incident_id": SYNTHETIC_ID, "metrics": metrics, "onset_s": 240}


def development():
    """Read the existing training-only cases without resampling or rounding their values."""
    from run_replay import digest, injection_offset, inputs, load_metrics

    records, labels = inputs(ROOT)
    cases = []
    for key, expected in records.items():
        path = ROOT / "data/blind" / key / "metrics.parquet"
        frame = load_metrics(path)
        if (
            digest(path) != expected
            or not (frame.index.to_series().diff().dropna().dt.total_seconds() == 1).all()
        ):
            raise ValueError("Development metrics changed or are not at 1 Hz.")
        cases.append(
            {
                "incident_id": key,
                "metrics": frame.astype(object).where(frame.notna(), None).to_dict("list"),
                "onset_s": injection_offset(frame.index[0], labels[key][1]),
            }
        )
    return cases


def encode(case, endpoint):
    fields = case if endpoint == "diagnose" else {k: case[k] for k in ("incident_id", "metrics")}
    return json.dumps(fields, allow_nan=False, separators=(",", ":")).encode()


def peak_bytes():
    """OS lifetime peak resident memory of the current process, including native arrays."""
    if sys.platform != "win32":
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024

    import ctypes as ct
    from ctypes import wintypes

    class Counters(ct.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ct.c_size_t),
            ("remaining", ct.c_size_t * 7),
        ]

    current = ct.windll.kernel32.GetCurrentProcess
    current.restype = wintypes.HANDLE
    counters = Counters()
    counters.cb = ct.sizeof(counters)
    get_info = ct.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    get_info.argtypes = (wintypes.HANDLE, ct.POINTER(Counters), wintypes.DWORD)
    if not get_info(current(), ct.byref(counters), counters.cb):
        raise ct.WinError(ct.get_last_error())
    return counters.PeakWorkingSetSize


def serve(pipe):
    import uvicorn

    from rootiq.api import analysis_app

    config = uvicorn.Config(analysis_app(), log_level="error", access_log=False)
    server = uvicorn.Server(config)
    with pipe, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            while not server.started:
                if not thread.is_alive():
                    raise RuntimeError("Server startup failed.")
                time.sleep(0.01)
            pipe.send(sock.getsockname()[1])
            while pipe.recv() == "sample":
                peak = peak_bytes()
                pipe.send((time.process_time(), peak))
        finally:
            server.should_exit = True
            thread.join(timeout=5)


def receive(pipe):
    if not pipe.poll(60):
        raise TimeoutError("The benchmark server did not respond.")
    return pipe.recv()


@contextmanager
def isolated_server():
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=serve, args=(child,))
    process.start()
    child.close()
    try:
        client = HTTPConnection("127.0.0.1", receive(parent), timeout=60)
        try:
            yield client, parent
        finally:
            client.close()
    finally:
        if process.is_alive():
            try:
                parent.send("stop")
            except OSError:
                pass
        parent.close()
        process.join(timeout=8)
        if process.is_alive():
            process.terminate()
            process.join()
        process.close()


def post(client, endpoint, body):
    start = time.perf_counter_ns()
    client.request("POST", "/v1/" + endpoint, body, {"Content-Type": "application/json"})
    response = client.getresponse()
    raw = response.read()
    elapsed = time.perf_counter_ns() - start
    if response.status != 200:
        raise RuntimeError(f"{endpoint} returned HTTP {response.status}. No timings published.")
    return raw, elapsed


def validate(case, endpoint, raw):
    """Check warmup semantics before comparing every timed response byte for byte."""
    data = json.loads(raw)
    key = case["incident_id"]
    width = len(case["metrics"])
    duration = len(next(iter(case["metrics"].values()))) - 1
    if data["incident_id"] != key:
        raise ValueError("Unexpected incident.")
    if endpoint == "replay":
        events = data["events"]
        if data["duration_s"] != duration or data["metrics"] != width:
            raise ValueError("Incomplete replay.")
        if key == SYNTHETIC_ID and [(e["kind"], e["second"]) for e in events] != [
            ("alert", 270),
            ("diagnosis", 420),
        ]:
            raise ValueError("Unexpected synthetic event times.")
        results = [e["result"] for e in events if e["kind"] == "diagnosis"]
    else:
        results = [data]
    if not results or any(r["incident_id"] != key or len(r["evidence"]) != width for r in results):
        raise ValueError("Missing diagnosis or incomplete evidence.")
    if key == SYNTHETIC_ID and results[0]["leaders"] != ["svc0"]:
        raise ValueError("Unexpected synthetic service.")
    return len(results)


def summarize(samples_ns, wall_s, cpu_s, peak):
    if not samples_ns or min(samples_ns) <= 0 or wall_s <= 0 or cpu_s < 0 or peak <= 0:
        raise ValueError("Invalid benchmark measurements.")
    count = len(samples_ns)
    return {
        "requests": count,
        "p50_ms": statistics.median(samples_ns) / 1e6,
        "p95_ms": sorted(samples_ns)[math.ceil(0.95 * count) - 1] / 1e6,
        "requests_per_s": count / wall_s,
        "wall_s": wall_s,
        "server_cpu_s": cpu_s,
        "cpu_one_core_pct": 100 * cpu_s / wall_s,
        "peak_mib": peak / 2**20,
    }


def measure(name, cases, endpoint, requests):
    bodies = [encode(case, endpoint) for case in cases]
    count = len(cases)
    warmup = max(5, count)
    rounds = math.ceil(requests / count)
    reference, details, samples = [], [], []
    with isolated_server() as (client, pipe):
        for i in range(warmup):
            j = i % count
            raw, _ = post(client, endpoint, bodies[j])
            if i < count:
                reference.append(raw)
                case = cases[j]
                details.append(
                    {
                        "recording": j + 1,
                        "metrics": len(case["metrics"]),
                        "samples": len(next(iter(case["metrics"].values()))),
                        "request_bytes": len(bodies[j]),
                        "response_bytes": len(raw),
                        "diagnoses": validate(case, endpoint, raw),
                    }
                )
            elif raw != reference[j]:
                raise ValueError("Response changed during warmup.")

        pipe.send("sample")
        cpu_start, warm_peak = receive(pipe)
        start = time.perf_counter()
        for i in range(rounds * count):
            j = i % count
            raw, elapsed = post(client, endpoint, bodies[j])
            if raw != reference[j]:
                raise ValueError("Timed response differs from warmup.")
            samples.append(elapsed)
        wall = time.perf_counter() - start
        pipe.send("sample")
        cpu_end, peak = receive(pipe)
    stats = summarize(samples, wall, cpu_end - cpu_start, peak)
    return {
        "profile": name,
        "endpoint": endpoint,
        "warmup": warmup,
        "peak_after_warmup_mib": warm_peak / 2**20,
        **stats,
        "cases": details,
        "latency_ns": samples,
    }


def profiles(include_development):
    if include_development:
        yield "Development", development()
    for width, samples in SHAPES:
        yield f"{width} x {samples}", [synthetic(width, samples)]


def environment():
    cpu = platform.processor()
    if sys.platform == "win32":
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        ) as key:
            cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    return {
        "started_utc": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "cpu": cpu,
        "logical_cpus": os.cpu_count(),
        "python": platform.python_version(),
        "openblas_threads": os.environ.get("OPENBLAS_NUM_THREADS"),
        "source_sha256": {
            path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            for path in (
                "scripts/run_performance.py",
                "src/rootiq/api/__init__.py",
                "src/rootiq/api/schemas.py",
                "src/rootiq/diagnosis.py",
                "src/rootiq/replay.py",
            )
        },
        "packages": {p: version(p) for p in ("numpy", "pandas", "fastapi", "uvicorn", "pydantic")},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", action="store_true", help="Include nine local recordings.")
    parser.add_argument(
        "--requests", type=int, default=100, help="Minimum per endpoint and profile."
    )
    args = parser.parse_args()
    if args.requests < 20:
        parser.error("Use at least 20 timed requests per profile.")
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    report = {"environment": environment(), "results": []}
    for name, cases in profiles(args.development):
        for endpoint in ENDPOINTS:
            print(f"Measuring {name} {endpoint} ...", flush=True)
            row = measure(name, cases, endpoint, args.requests)
            report["results"].append(row)
            print(
                f"{row['requests']} calls, p50 {row['p50_ms']:.2f} ms, "
                f"p95 {row['p95_ms']:.2f} ms, {row['requests_per_s']:.2f} requests/s, "
                f"{row['cpu_one_core_pct']:.1f}% CPU, {row['peak_mib']:.1f} MiB peak",
                flush=True,
            )

    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "measurements.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    from performance_report import write

    write(report, OUTPUT)
    print(OUTPUT / "index.html")


if __name__ == "__main__":
    main()
