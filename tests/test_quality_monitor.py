"""Regression tests for CareBridge local quality-alert policy."""

import json

import pytest

from carebridge_quality_monitor import (
    Thresholds,
    assess,
    record_transition,
    transition,
)


@pytest.mark.parametrize(
    "total,rejected,timed,p95,expected_status,rate_status,latency_status",
    [
        (10000, 2000, 10000, 0.006, "ALERT", "BREACH", "PASS"),
        (1000, 50, 1000, 0.006, "HEALTHY", "PASS", "PASS"),
        (1000, 100, 1000, 0.010, "HEALTHY", "PASS", "PASS"),
        (1000, 200, 1000, 0.050, "ALERT", "BREACH", "BREACH"),
        (20, 20, 20, 0.050, "INSUFFICIENT", "INSUFFICIENT", "INSUFFICIENT"),
        (1000, 0, 0, None, "INSUFFICIENT", "PASS", "INSUFFICIENT"),
        (0, 0, 0, None, "INSUFFICIENT", "INSUFFICIENT", "INSUFFICIENT"),
    ],
)
def test_threshold_assessment(total, rejected, timed, p95, expected_status, rate_status, latency_status):
    result = assess(total, rejected, timed, p95)
    assert result.status == expected_status
    assert [rule.status for rule in result.rules] == [rate_status, latency_status]


def test_transition_deduplicates_and_recovers():
    alert = assess(1000, 200, 1000, 0.006)
    continued = assess(1000, 300, 1000, 0.007)
    healthy = assess(1000, 50, 1000, 0.006)
    assert transition(None, alert) == "BREACH"
    assert transition(alert.signature, continued) is None
    assert transition(continued.signature, healthy) == "RECOVERED"
    assert transition(healthy.signature, healthy) is None


def test_invalid_threshold_is_rejected():
    with pytest.raises(ValueError):
        Thresholds(max_rejection_pct=101)
    with pytest.raises(ValueError):
        Thresholds(max_p95_ms=float("inf"))


def test_local_event_log(tmp_path):
    path = tmp_path / "alerts.jsonl"
    result = assess(1000, 200, 1000, 0.006)
    scope = {"source_system": "SYNTHETIC_WORKLOAD_TEST", "run_id": "fixture", "window_minutes": None}
    event = record_transition(path, "BREACH", scope, Thresholds(), result)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["event_id"] == event["event_id"]
    assert saved["environment"] == "SYNTHETIC_DEMO"
    assert saved["assessment"]["status"] == "ALERT"
    assert saved["scope"]["run_id"] == "fixture"
    assert "message" not in saved
