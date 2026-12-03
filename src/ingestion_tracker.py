import os
import psycopg



def connect_db():
    password = os.environ.get("PGPASSWORD")

    if not password:
        raise RuntimeError("PGPASSWORD is not configured")

    return psycopg.connect(
        host=os.environ.get("PGHOST", "localhost"),
        port=int(os.environ.get("PGPORT", "5432")),
        dbname=os.environ.get("PGDATABASE", "healthcare_interop"),
        user=os.environ.get("PGUSER", "healthcare_app"),
        password=password,
        connect_timeout=10
    )

def register_message(control_id, message_type, source):
    with connect_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO hl7_messages (
                    hl7_control_id,
                    message_type,
                    source_system,
                    processing_status
                )
                VALUES (%s, %s, %s, 'RECEIVED')
                ON CONFLICT (source_system, hl7_control_id)
                DO NOTHING
                RETURNING message_id
            """, (control_id, message_type, source))

            row = cur.fetchone()

            if row is None:
                raise ValueError(
                    "Message already registered. "
                    "Use its existing record for retries."
                )

            message_id = row[0]

            cur.execute("""
                INSERT INTO pipeline_audit_logs (
                    message_id, event_type,
                    event_status, details
                )
                VALUES (%s, 'MESSAGE_RECEIVED',
                        'SUCCESS', 'Message registered')
            """, (message_id,))

    return message_id


def update_status(message_id, status, details=None):
    allowed = {"PROCESSING", "COMPLETED", "FAILED"}

    if status not in allowed:
        raise ValueError("Unsupported processing status")

    previous_status = {
        "PROCESSING": "RECEIVED",
        "COMPLETED": "PROCESSING",
        "FAILED": "PROCESSING"
    }[status]

    with connect_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE hl7_messages
                SET processing_status = %s,
                    processed_at = CASE
                        WHEN %s IN ('COMPLETED', 'FAILED')
                        THEN CURRENT_TIMESTAMP
                        ELSE NULL
                    END,
                    error_message = CASE
                        WHEN %s = 'FAILED' THEN %s
                        ELSE NULL
                    END
                WHERE message_id = %s
                  AND processing_status = %s
                RETURNING message_id
            """, (
                status, status, status, details,
                message_id, previous_status
            ))

            if cur.fetchone() is None:
                raise ValueError(
                    "Message missing or invalid status transition"
                )

            cur.execute("""
                INSERT INTO pipeline_audit_logs (
                    message_id,
                    event_type,
                    event_status,
                    details
                )
                VALUES (%s, 'STATUS_CHANGED', %s, %s)
            """, (message_id, status, details))

    print(f"Message {message_id}: {status}")
