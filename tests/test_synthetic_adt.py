from pathlib import Path
from unittest.mock import Mock

import importlib


def test_adt_uses_synthetic_message(monkeypatch):

    root = Path(__file__).resolve().parents[1]

    monkeypatch.syspath_prepend(
        str(root / "src")
    )

    pipeline = importlib.import_module(
        "unified_adt_pipeline"
    )

    state = {
        "control_id": "AUTO-SYNTHETIC-TEST",
        "patient_id": "synthetic-test-patient",
        "identifier_system": (
            "urn:uuid:00000000-0000-4000-8000-000000000001"
        )
    }

    spy = Mock(
        wraps=pipeline.parse_validated_adt
    )

    monkeypatch.setattr(
        pipeline,
        "parse_validated_adt",
        spy
    )

    patient, encounter = pipeline.build_resources(
        state
    )

    spy.assert_called_once()

    actual_message = spy.call_args.args[0]

    segments = pipeline.parse_hl7(
        actual_message
    )

    assert segments["MSH"][0][9] == state["control_id"]

    assert segments["PID"][0][3].startswith(
        state["patient_id"] + "^"
    )

    assert segments["PID"][0][5] == "SYNTHETIC^PATIENT"

    assert segments["PID"][0][7] == "20000101"

    assert patient["id"] == state["patient_id"]