"""The development cooldown study must isolate service clocks and preserve real alerts."""

from pathlib import Path

import pandas as pd
import pytest

from rootiq.replay import BIN, COOLDOWN, FIRST_CHECK, _detect, replay


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import study_cooldown

    return study_cooldown


def test_services_have_independent_clocks_and_simultaneous_alerts_merge(study):
    up = {"direction": "up"}
    t = FIRST_CHECK
    owners = {"shop_cpu": "shop", "shop_mem": "shop", "cart_cpu": "cart"}
    rows = [
        (t, 3, {"shop_cpu": up}),
        (t + BIN, 3, {"shop_mem": up, "cart_cpu": up}),
        (t + COOLDOWN - BIN, 3, {}),
        (t + COOLDOWN, 3, {"shop_mem": up, "cart_cpu": up}),
        (t + 2 * COOLDOWN, 3, {"shop_cpu": up, "cart_cpu": up}),
    ]
    alerts = study.service_alerts(rows, owners)
    assert [event["alert_id"] for event in alerts] == ["A001", "A002", "A003", "A004"]
    assert [set(event["signals"]) for event in alerts] == [
        {"shop_cpu"},
        {"cart_cpu"},
        {"shop_mem"},
        {"shop_cpu", "cart_cpu"},
    ]
    assert alerts[1]["second"] == t + BIN
    assert len(_detect(rows)[1]) == 3


def test_earlier_unrelated_alert_can_hide_a_sustained_shift(study):
    key = "inc_" + "1" * 32
    metrics = pd.DataFrame(
        {"redis_diskio": [1] * 240 + [6] * 221, "shop_cpu": [1] * 275 + [9] * 186},
        index=pd.date_range("2026-01-01", periods=461, freq="s", tz="UTC"),
    )
    result = study.compare(key, metrics)
    assert result["Global"] == replay(key, metrics)
    assert [e["second"] for e in result["Global"]["events"]] == [270, 420]
    events = result["Per service"]["events"]
    assert [e["second"] for e in events] == [270, 305, 420, 455]
    assert list(events[1]["signals"]) == ["shop_cpu"]
    assert events[3]["alert_id"] == events[1]["alert_id"]
    assert events[2] == result["Global"]["events"][1]
