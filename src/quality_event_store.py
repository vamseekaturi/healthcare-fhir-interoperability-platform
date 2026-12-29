from uuid import uuid4
from psycopg.types.json import Jsonb

if __package__:
    from .ingestion_tracker import connect_db
else:
    from ingestion_tracker import connect_db


def record_quality_event(
    result,
    *,
    source_system,
    expected_message_type,
    duration_ms,
    hl7_control_id=None,
    run_id=None
):

    event_id = uuid4()

    status = (
        "ACCEPTED"
        if result.is_valid
        else "REJECTED"
    )

    issues = [
        {
            "code": issue.code,
            "field": issue.field
        }
        for issue in result.issues
    ]

    with connect_db() as conn:

        with conn.cursor() as cur:

            cur.execute("""
                INSERT INTO public.data_quality_events (
                    event_id,
                    source_system,
                    expected_message_type,
                    validation_status,
                    issues,
                    validation_duration_ms,
                    hl7_control_id,
                    run_id
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                event_id,
                source_system,
                expected_message_type,
                status,
                Jsonb(issues),
                round(duration_ms, 3),
                hl7_control_id,
                run_id
            ))

    return event_id