import pytest

from src.clinical_data_quality import validate_message


VALID_MESSAGE = (
    r"MSH|^~\&|DEMO_EHR|HOSPITAL|FHIR|FACILITY|"
    "20261221120000||ADT^A01|MSG001|P|2.5.1\r"
    "PID|1||SYN1001^^^DEMO^MR||DEMO^PATIENT\r"
)


def test_valid_message():

    result = validate_message(VALID_MESSAGE)

    assert result.is_valid is True
    assert result.issues == []


@pytest.mark.parametrize(
    "message,expected_error",
    [
        ("", "DQ001"),

        (
            VALID_MESSAGE.replace(r"^~\&", "INVALID"),
            "DQ002"
        ),

        (
            VALID_MESSAGE.replace("ADT^A01", ""),
            "DQ003"
        ),

        (
            VALID_MESSAGE.replace("MSG001", ""),
            "DQ004"
        ),

        (
            VALID_MESSAGE.split("\r")[0],
            "DQ005"
        ),

        (
            VALID_MESSAGE.replace("SYN1001^^^DEMO^MR", ""),
            "DQ006"
        ),
    ]
)
def test_invalid_messages(message, expected_error):

    result = validate_message(message)

    assert result.is_valid is False

    assert expected_error in [
        issue.code for issue in result.issues
    ]