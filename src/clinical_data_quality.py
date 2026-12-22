from dataclasses import dataclass


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    field: str
    message: str


@dataclass
class ValidationResult:
    issues: list[ValidationIssue]

    @property
    def is_valid(self) -> bool:
        return len(self.issues) == 0


def get_field(fields: list[str], index: int) -> str:
    if index >= len(fields):
        return ""

    return fields[index].strip()


def has_value(value: str) -> bool:
    return bool(value.strip()) and value.strip() != '""'


def validate_message(raw_message: str) -> ValidationResult:

    issues = []

    segments = [
        line for line in raw_message.splitlines()
        if line.strip()
    ]

    if not segments or not segments[0].startswith("MSH|"):
        issues.append(
            ValidationIssue(
                code="DQ001",
                field="MSH",
                message="Expected a pipe-delimited MSH header"
            )
        )

        return ValidationResult(issues)

    header = segments[0].split("|")

    if get_field(header, 1) != r"^~\&":
        issues.append(
            ValidationIssue(
                code="DQ002",
                field="MSH-2",
                message="Unsupported encoding characters"
            )
        )

        return ValidationResult(issues)

    message_type = get_field(header, 8)
    control_id = get_field(header, 9)

    if message_type.split("^")[:2] != ["ADT", "A01"]:
        issues.append(
            ValidationIssue(
                code="DQ003",
                field="MSH-9",
                message="Expected an ADT^A01 message"
            )
        )

    if not has_value(control_id):
        issues.append(
            ValidationIssue(
                code="DQ004",
                field="MSH-10",
                message="Message control ID is missing"
            )
        )

    if message_type.split("^")[:2] != ["ADT", "A01"]:
        return ValidationResult(issues)

    patient_segment = next(
        (
            segment for segment in segments
            if segment.startswith("PID|")
        ),
        None
    )

    if patient_segment is None:

        issues.append(
            ValidationIssue(
                code="DQ005",
                field="PID",
                message="Patient segment is missing"
            )
        )

    else:

        patient_fields = patient_segment.split("|")

        identifiers = get_field(patient_fields, 3)

        valid_identifier = any(
            has_value(identifier.split("^")[0])
            for identifier in identifiers.split("~")
        )

        if not valid_identifier:

            issues.append(
                ValidationIssue(
                    code="DQ006",
                    field="PID-3",
                    message="Patient identifier is missing"
                )
            )

    return ValidationResult(issues)