import pytest

from src.clinical_data_quality import validate_message


ORU_MESSAGE = (
    r"MSH|^~\&|LAB|HOSPITAL|FHIR|FACILITY|"
    "20261221120000||ORU^R01|ORU001|P|2.5.1\r"
    "PID|1||SYN1001^^^DEMO^MR||DEMO^PATIENT\r"
    "OBR|1||ORDER001|LAB001^Lab Panel\r"
    "OBX|1|NM|2345-7^Glucose^LN||95|mg/dL\r"
    "OBX|2|NM|718-7^Hemoglobin^LN||13|g/dL\r"
)


SIU_MESSAGE = (
    r"MSH|^~\&|SCHEDULER|HOSPITAL|FHIR|FACILITY|"
    "20261221120000||SIU^S12|SIU001|P|2.5.1\r"
    "SCH|APT001|FILL001\r"
    "PID|1||SYN1001^^^DEMO^MR||DEMO^PATIENT\r"
)


@pytest.mark.parametrize(
    "message",
    [ORU_MESSAGE, SIU_MESSAGE],
    ids=["valid_oru", "valid_siu"]
)
def test_valid_message_profiles(message):

    result = validate_message(message)

    assert result.is_valid is True


@pytest.mark.parametrize(
    "message,expected_error",
    [
        (
            ORU_MESSAGE.replace(
                "OBR|1||ORDER001|LAB001^Lab Panel\r",
                ""
            ),
            "DQ101"
        ),

        (
            "\r".join(
                segment
                for segment in ORU_MESSAGE.split("\r")
                if not segment.startswith("OBX|")
            ),
            "DQ102"
        ),

        (
            ORU_MESSAGE.replace(
                "718-7^Hemoglobin^LN",
                ""
            ),
            "DQ103"
        ),

        (
            ORU_MESSAGE.replace(
                "PID|1||SYN1001^^^DEMO^MR||DEMO^PATIENT\r",
                ""
            ),
            "DQ005"
        ),

        (
            SIU_MESSAGE.replace(
                "SCH|APT001|FILL001\r",
                ""
            ),
            "DQ201"
        ),

        (
            SIU_MESSAGE.replace(
                "SCH|APT001|FILL001",
                "SCH||"
            ),
            "DQ202"
        ),

        (
            SIU_MESSAGE.replace(
                "SYN1001^^^DEMO^MR",
                ""
            ),
            "DQ006"
        ),
    ],
    ids=[
        "missing_obr",
        "missing_all_obx",
        "invalid_second_obx",
        "missing_oru_patient",
        "missing_sch",
        "missing_appointment_ids",
        "missing_siu_patient_id"
    ]
)
def test_invalid_message_profiles(
    message,
    expected_error
):

    result = validate_message(message)

    assert result.is_valid is False

    assert expected_error in [
        issue.code for issue in result.issues
    ]


def test_siu_alternative_appointment_id():

    message = SIU_MESSAGE.replace(
        "SCH|APT001|FILL001",
        "SCH||FILL001"
    )

    result = validate_message(message)

    assert result.is_valid is True