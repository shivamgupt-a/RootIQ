# RootIQ documentation

[Live demo](https://rootiq-demo.shivamgupt002.chatgpt.site) · [Project overview](../README.md) · [Docker quickstart](../README.md#run-the-full-stack-locally) · [Local setup](#windows-setup) · [Experiment guide](experiments.md)

## Start here

| I want to… | Start with |
| --- | --- |
| See a complete investigation | [Checkout incident case study](portfolio.md) and [one-minute demo](release.md#one-minute-walkthrough) |
| Send a recording to the API | [Request format and PowerShell examples](api.md#analyze-a-new-recording) |
| Understand an alert or an unranked result | [Replay timeline](replay.md) and [diagnosis evidence](diagnosis.md) |
| Explore the nine development recordings | [Prepare the recordings](experiments.md#development-replay) and [use the dashboard](dashboard.md) |
| Review the implementation | [Architecture](architecture.md), [release checks](release.md) and [performance measurements](performance.md) |

## Windows setup

Run PowerShell from the cloned `RootIQ` directory. The commands below use
Python 3.12, the version tested in CI. The dashboard also needs Node.js
22.12 or later and npm. CI uses Node.js 24.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt -r requirements-api.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e ".[dev,api,eda]"
.\.venv\Scripts\python.exe -m pip check
```

Every command uses the project interpreter directly. Virtual environment
activation is optional. For the API alone, continue to the
[server instructions](api.md#start-the-service).

## Run the dashboard

Build the dashboard once and repeat the build after changing its source.

```powershell
npm.cmd --prefix dashboard ci --ignore-scripts
npm.cmd --prefix dashboard run build
.\.venv\Scripts\python.exe -B -m uvicorn rootiq.api:analysis_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

Open [RootIQ](http://127.0.0.1:8000/) and
[the API explorer](http://127.0.0.1:8000/docs). The default server runs
a synthetic example with an empty recording catalog. Keep this
unauthenticated service on loopback. Stop it with **Ctrl+C**.

For saved recordings, first [generate the development replay](experiments.md#development-replay).
Then start the server with the archive enabled.

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn rootiq.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

## Run the tests

After installing both sets of dependencies, run these checks from the
repository root. They use synthetic fixtures and require no RCAEval downloads.

```powershell
.\.venv\Scripts\python.exe -B -m ruff check .
.\.venv\Scripts\python.exe -B -m ruff format --check .
.\.venv\Scripts\python.exe -B -m pytest -q
node --test tests/replay_player.test.cjs
npm.cmd --prefix dashboard test
npm.cmd --prefix dashboard run build
.\.venv\Scripts\python.exe -B scripts/build_demo.py
node dashboard/tests/portable.mjs
```

For HTTP, Chrome and container checks, see the [release guide](release.md).
For a workspace with saved research results, use the
[offline audit](checkpoint.md#repeat-the-local-audit).

## Research reference

The [experiment guide](experiments.md) lists the preparation and evaluation
commands in order. The studies below explain the choices behind them.

| Study | Methods and results |
| --- | --- |
| Data preparation | [Dataset audit](dataset_audit.md) · [Exploratory analysis](eda_workflow.md) |
| RE1 detector selection | [Statistical baseline](statistical_baseline.md) · [Scenario split and Isolation Forest](scenario_split.md) · [Dependency timing](dependency_study.md) |
| RE2 evidence selection | [Metrics, logs and traces](re2_evidence.md) · [Evidence fusion](re2_fusion.md) · [Temporal graph](re2_temporal_graph.md) |
| RE2 evaluation | [Validation protocol](re2_validation.md) · [Held-out test](re2_test.md) |
| Automatic detection | [Alert policies](alert_study.md) · [Independent replay](independent_replay.md) · [Cooldown experiment](checkpoint.md#cooldown-experiment) |
| Cross-application comparison | [N-Sigma and BARO ranking benchmarks](published_benchmark.md) |
