from dataclasses import dataclass
from collections.abc import Mapping

if __package__:
    from .validation_profiles import (
        DEFAULT_PROFILES,
        ValidationProfile
    )
else:
    from validation_profiles import (
        DEFAULT_PROFILES,
        ValidationProfile
    )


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


def has_identifier(value: str) -> bool:

    return any(
        has_value(identifier.split("^")[0])
        for identifier in value.split("~")
    )


def validate_message(
    raw_message: str,
    profiles: Mapping[str, ValidationProfile] | None = None
) -> ValidationResult:

    issues = []

    if profiles is None:
        profiles = DEFAULT_PROFILES

    segments = [
        line for line in raw_message.splitlines()
        if line.strip()
    ]

    if not segments or not segments[0].startswith("MSH|"):

        return ValidationResult([
            ValidationIssue(
                "DQ001",
                "MSH",
                "Expected a pipe-delimited MSH header"
            )
        ])

    header = segments[0].split("|")

    if get_field(header, 1) != r"^~\&":

        return ValidationResult([
            ValidationIssue(
                "DQ002",
                "MSH-2",
                "Unsupported encoding characters"
            )
        ])

    message_type = "^".join(
        get_field(header, 8).split("^")[:2]
    )

    control_id = get_field(header, 9)

    profile = profiles.get(message_type)

    if profile is None:

        issues.append(
            ValidationIssue(
                "DQ003",
                "MSH-9",
                "Missing or unsupported message type"
            )
        )

    if not has_value(control_id):

        issues.append(
            ValidationIssue(
                "DQ004",
                "MSH-10",
                "Message control ID is missing"
            )
        )

    if profile is None:
        return ValidationResult(issues)

    segment_map = {}

    for segment in segments:

        fields = segment.split("|")

        if len(fields) > 1:

            segment_map.setdefault(
                fields[0],
                []
            ).append(fields)

    for rule in profile.required_segments:

        if rule.segment not in segment_map:

            issues.append(
                ValidationIssue(
                    rule.code,
                    rule.segment,
                    rule.message
                )
            )

    for rule in profile.required_fields:

        occurrences = segment_map.get(
            rule.segment,
            []
        )

        for position, fields in enumerate(
            occurrences,
            start=1
        ):

            indexes = (
                rule.field,
                *rule.alternative_fields
            )

            values = [
                get_field(fields, index)
                for index in indexes
            ]

            if rule.kind == "identifier":

                valid = any(
                    has_identifier(value)
                    for value in values
                )

            else:

                valid = any(
                    has_value(value)
                    for value in values
                )

            if not valid:

                segment_label = rule.segment

                if len(occurrences) > 1:
                    segment_label += f"[{position}]"

                field_label = " or ".join(
                    f"{segment_label}-{index}"
                    for index in indexes
                )

                issues.append(
                    ValidationIssue(
                        rule.code,
                        field_label,
                        rule.message
                    )
                )

    return ValidationResult(issues)