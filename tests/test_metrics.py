"""Exercise ingestion invariants before any detector is introduced."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rootiq.data import load_metrics, summarize_metrics


def write_fixture(tmp_path: Path, **columns: list) -> Path:
    path = tmp_path / "metrics.parquet"
    pd.DataFrame(columns).to_parquet(path, index=False)
    return path


def test_sorting_preserves_missing_observations(tmp_path: Path) -> None:
    path = write_fixture(tmp_path, time=[3, 1, 2], service_cpu=[30.0, 10.0, np.nan])
    result = load_metrics(path)
    assert str(result.index.tz) == "UTC"
    assert result.iloc[0, 0] == 10.0
    assert pd.isna(result.iloc[1, 0])
    assert result.iloc[2, 0] == 30.0


@pytest.mark.parametrize("times", [[1, 1], [1, np.nan], [1, np.inf], [True, False], [-(2**63), 2]])
def test_invalid_timestamps_rejected(tmp_path: Path, times: list) -> None:
    path = write_fixture(tmp_path, time=times, service_cpu=[1.0, 2.0])
    with pytest.raises(ValueError):
        load_metrics(path)


@pytest.mark.parametrize("values", [["fault", "healthy"], [1.0, np.inf], [True, False]])
def test_invalid_metrics_rejected(tmp_path: Path, values: list) -> None:
    path = write_fixture(tmp_path, time=[1, 2], service_cpu=values)
    with pytest.raises(ValueError):
        load_metrics(path)


def test_later_values_cannot_change_selected_prefix(tmp_path: Path) -> None:
    path = write_fixture(tmp_path, time=[1, 2, 3], service_cpu=[1.0, np.nan, 5.0])
    cutoff = "1970-01-01T00:00:02+00:00"
    before = load_metrics(path, observation_end=cutoff)
    write_fixture(tmp_path, time=[1, 2, 3], service_cpu=[1.0, np.nan, 9000.0])
    pd.testing.assert_frame_equal(before, load_metrics(path, observation_end=cutoff))


def test_cutoff_requires_timezone(tmp_path: Path) -> None:
    path = write_fixture(tmp_path, time=[1, 2], service_cpu=[1.0, 2.0])
    with pytest.raises(ValueError, match="timezone"):
        load_metrics(path, observation_end="1970-01-01T00:00:02")


@pytest.mark.parametrize("future", [[3, 3], [3, 4]])
def test_invalid_readings_after_cutoff_cannot_block_replay(tmp_path, future):
    path = write_fixture(tmp_path, time=[1, 2, *future], service_cpu=[1.0, 2.0, 3.0, np.inf])
    prefix = load_metrics(path, observation_end="1970-01-01T00:00:02Z")
    assert prefix.service_cpu.tolist() == [1.0, 2.0]
    with pytest.raises(ValueError):
        load_metrics(path)


def test_cadence_uses_observed_metric_times(tmp_path: Path) -> None:
    path = write_fixture(
        tmp_path,
        time=[1, 2, 3, 4],
        service_cpu=[1.0, 2.0, 3.0, 4.0],
        other_cpu=[1.0, np.nan, 3.0, np.nan],
    )
    summary = summarize_metrics(load_metrics(path))
    assert summary["metrics"]["service_cpu"]["observed_median_interval_seconds"] == 1
    assert summary["metrics"]["other_cpu"]["observed_median_interval_seconds"] == 2
    assert summary["metrics"]["other_cpu"]["missing_fraction"] == 0.5


def test_loader_does_not_read_sibling_ground_truth(tmp_path: Path) -> None:
    path = write_fixture(tmp_path, time=[1, 2], service_cpu=[1.0, 2.0])
    labels = tmp_path / "ground_truth.json"
    labels.write_text('{"root_cause_service": "a"}', encoding="utf-8")
    before = load_metrics(path)
    labels.write_text('{"root_cause_service": "b"}', encoding="utf-8")
    pd.testing.assert_frame_equal(before, load_metrics(path))
