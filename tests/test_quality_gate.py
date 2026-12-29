from unittest.mock import Mock

import pytest

from src.quality_gate import (
    parse_with_quality_gate,
    DataQualityRejected
)


VALID_ADT = (
    r"MSH|^~\&|EHR|HOSPITAL|FHIR|FACILITY|"
    "20261222120000||ADT^A01|MSG001|P|2.5.1\r"
    "PID|1||SYN1001^^^DEMO^MR||DEMO^PATIENT\r"
)


def test_quality_gate_accepts_valid_message():

    parser = Mock(
        return_value={"PID": ["synthetic patient"]}
    )

    result = parse_with_quality_gate(
        VALID_ADT,
        expected_type="ADT^A01",
        parser=parser
    )

    parser.assert_called_once_with(VALID_ADT)

    assert result == {
        "PID": ["synthetic patient"]
    }


def test_quality_gate_blocks_invalid_message():

    parser = Mock()

    invalid_message = VALID_ADT.replace(
        "SYN1001^^^DEMO^MR",
        ""
    )

    with pytest.raises(DataQualityRejected) as error:

        parse_with_quality_gate(
            invalid_message,
            expected_type="ADT^A01",
            parser=parser
        )

    parser.assert_not_called()

    assert "DQ006" in str(error.value)


def test_quality_gate_blocks_wrong_message_type():

    parser = Mock()

    oru_message = (
        VALID_ADT.replace("ADT^A01", "ORU^R01")
        + "OBR|1||ORDER001|LAB001^Lab Panel\r"
        + "OBX|1|NM|2345-7^Glucose^LN||95|mg/dL\r"
    )

    with pytest.raises(DataQualityRejected) as error:

        parse_with_quality_gate(
            oru_message,
            expected_type="ADT^A01",
            parser=parser
        )

    parser.assert_not_called()

    assert "DQ003" in str(error.value)

def test_gate_records_accepted_event():

    recorder = Mock()
    parser = Mock(return_value={})

    parse_with_quality_gate(
        VALID_ADT,
        expected_type="ADT^A01",
        parser=parser,
        event_recorder=recorder
    )

    recorder.assert_called_once()

    result = recorder.call_args.args[0]

    assert result.is_valid is True

    assert (
        recorder.call_args.kwargs["duration_ms"] >= 0
    )

    parser.assert_called_once()


def test_gate_records_rejected_event():

    recorder = Mock()
    parser = Mock()

    invalid_message = VALID_ADT.replace(
        "SYN1001^^^DEMO^MR",
        ""
    )

    with pytest.raises(DataQualityRejected):

        parse_with_quality_gate(
            invalid_message,
            expected_type="ADT^A01",
            parser=parser,
            event_recorder=recorder
        )

    recorder.assert_called_once()

    result = recorder.call_args.args[0]

    assert result.is_valid is False

    parser.assert_not_called()


def test_gate_blocks_parser_if_logging_fails():

    recorder = Mock(
        side_effect=RuntimeError("Audit unavailable")
    )

    parser = Mock()

    with pytest.raises(
        RuntimeError,
        match="Audit unavailable"
    ):

        parse_with_quality_gate(
            VALID_ADT,
            expected_type="ADT^A01",
            parser=parser,
            event_recorder=recorder
        )

    parser.assert_not_called()