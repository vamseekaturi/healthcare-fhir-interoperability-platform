from time import perf_counter

if __package__:
    from .clinical_data_quality import validate_message
    from .validation_profiles import DEFAULT_PROFILES
else:
    from clinical_data_quality import validate_message
    from validation_profiles import DEFAULT_PROFILES


class DataQualityRejected(ValueError):

    def __init__(self, result):

        self.result = result

        details = "; ".join(
            f"{issue.code} ({issue.field}): {issue.message}"
            for issue in result.issues
        )

        super().__init__(
            f"Message rejected by quality gate: {details}"
        )


def parse_with_quality_gate(
    raw_message,
    *,
    expected_type,
    parser,
    event_recorder=None
):

    if expected_type not in DEFAULT_PROFILES:
        raise ValueError(
            "Unsupported pipeline validation profile"
        )

    start = perf_counter()

    result = validate_message(
        raw_message,
        profiles={
            expected_type: DEFAULT_PROFILES[expected_type]
        }
    )

    duration_ms = (perf_counter() - start) * 1000

    if event_recorder is not None:

        event_recorder(
            result,
            expected_message_type=expected_type,
            duration_ms=duration_ms
        )

    if not result.is_valid:
        raise DataQualityRejected(result)

    return parser(raw_message)