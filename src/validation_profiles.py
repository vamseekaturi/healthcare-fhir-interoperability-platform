from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class SegmentRule:
    segment: str
    code: str
    message: str


@dataclass(frozen=True)
class FieldRule:
    segment: str
    field: int
    code: str
    message: str
    kind: Literal["non_empty", "identifier"] = "non_empty"
    alternative_fields: tuple[int, ...] = ()


@dataclass(frozen=True)
class ValidationProfile:
    required_segments: tuple[SegmentRule, ...] = ()
    required_fields: tuple[FieldRule, ...] = ()


PATIENT_SEGMENT = SegmentRule(
    "PID",
    "DQ005",
    "Patient segment is missing"
)

PATIENT_IDENTIFIER = FieldRule(
    "PID",
    3,
    "DQ006",
    "Patient identifier is missing",
    "identifier"
)


DEFAULT_PROFILES = {

    "ADT^A01": ValidationProfile(

        required_segments=(
            PATIENT_SEGMENT,
        ),

        required_fields=(
            PATIENT_IDENTIFIER,
        )
    ),

    "ORU^R01": ValidationProfile(

        required_segments=(

            PATIENT_SEGMENT,

            SegmentRule(
                "OBR",
                "DQ101",
                "Observation request segment is missing"
            ),

            SegmentRule(
                "OBX",
                "DQ102",
                "Observation result segment is missing"
            ),
        ),

        required_fields=(

            PATIENT_IDENTIFIER,

            FieldRule(
                "OBX",
                3,
                "DQ103",
                "Observation identifier is missing",
                "identifier"
            ),
        )
    ),

    "SIU^S12": ValidationProfile(

        required_segments=(

            PATIENT_SEGMENT,

            SegmentRule(
                "SCH",
                "DQ201",
                "Scheduling segment is missing"
            ),
        ),

        required_fields=(

            PATIENT_IDENTIFIER,

            FieldRule(
                segment="SCH",
                field=1,
                code="DQ202",
                message="Appointment identifier is missing",
                kind="identifier",
                alternative_fields=(2,)
            ),
        )
    )
}