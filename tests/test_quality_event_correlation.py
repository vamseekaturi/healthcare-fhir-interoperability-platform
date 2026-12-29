from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import src.quality_event_store as store


@pytest.mark.parametrize("is_valid", [True, False])
@pytest.mark.parametrize("with_correlation", [True, False])
def test_quality_event_correlation(
    monkeypatch,
    is_valid,
    with_correlation
):

    connection = MagicMock()

    cursor = (
        connection.__enter__.return_value
        .cursor.return_value
        .__enter__.return_value
    )

    monkeypatch.setattr(
        store,
        "connect_db",
        lambda: connection
    )

    result = SimpleNamespace(
        is_valid=is_valid,
        issues=[] if is_valid else [
            SimpleNamespace(
                code="DQ006",
                field="PID-3"
            )
        ]
    )

    correlation = (
        {
            "hl7_control_id": "AUTO-TEST-001",
            "run_id": "observability-test"
        }
        if with_correlation
        else {}
    )

    event_id = store.record_quality_event(
        result,
        source_system="SYNTHETIC_TEST",
        expected_message_type="ADT^A01",
        duration_ms=0.125,
        **correlation
    )

    cursor.execute.assert_called_once()

    sql, params = cursor.execute.call_args.args

    assert "hl7_control_id" in sql
    assert "run_id" in sql
    assert len(params) == 8
    assert params[0] == event_id

    assert params[3] == (
        "ACCEPTED" if is_valid else "REJECTED"
    )

    assert params[6] == correlation.get("hl7_control_id")
    assert params[7] == correlation.get("run_id")
