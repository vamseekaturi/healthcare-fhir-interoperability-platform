
from datetime import datetime, timezone, timedelta


def claim_retry(cursor, message_id, stale_minutes=15):
    cursor.execute("""
        SELECT processing_status, processed_at
        FROM hl7_messages
        WHERE message_id = %s
        FOR UPDATE NOWAIT
    """, (message_id,))

    row = cursor.fetchone()

    if row is None:
        raise ValueError("HL7 message not found")

    status, processed_at = row

    if status == "COMPLETED":
        raise ValueError(
            "Completed message cannot be retried"
        )

    if status == "RECEIVED":
        raise ValueError(
            "Message has not started processing"
        )

    if status == "PROCESSING":
        raise ValueError(
            "Processing message requires separate "
            "stale-run investigation"
        )

    if status != "FAILED":
        raise ValueError(
            f"Unsupported retry state: {status}"
        )

    cursor.execute("""
        UPDATE hl7_messages
        SET processing_status = 'PROCESSING',
            processed_at = NULL,
            error_message = NULL
        WHERE message_id = %s
          AND processing_status = 'FAILED'
        RETURNING message_id
    """, (message_id,))

    if cursor.fetchone() is None:
        raise RuntimeError("Retry claim failed")

    cursor.execute("""
        INSERT INTO pipeline_audit_logs (
            message_id,
            event_type,
            event_status,
            details
        )
        VALUES (
            %s,
            'RETRY_STARTED',
            'PROCESSING',
            'Failed message claimed for retry'
        )
    """, (message_id,))

    return message_id
