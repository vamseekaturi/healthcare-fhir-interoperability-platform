
from uuid import uuid4
from ingestion_tracker import (
    register_message,
    update_status,
    connect_db
)


def main():
    control_id = "TEST-" + uuid4().hex[:12]

    print("Testing automatic ingestion tracking...")

    message_id = register_message(
        control_id,
        "ADT^A01",
        "SYNTHETIC_TEST"
    )

    print("Message registered:", message_id)

    update_status(message_id, "PROCESSING")

    # Deliberately simulate a processing failure.
    update_status(
        message_id,
        "FAILED",
        "Synthetic failure for audit testing"
    )

    with connect_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            status = cur.fetchone()[0]
            assert status == "FAILED"

            cur.execute("""
                SELECT event_type, event_status
                FROM pipeline_audit_logs
                WHERE message_id = %s
                ORDER BY audit_id
            """, (message_id,))

            events = cur.fetchall()

            assert events == [
                ("MESSAGE_RECEIVED", "SUCCESS"),
                ("STATUS_CHANGED", "PROCESSING"),
                ("STATUS_CHANGED", "FAILED")
            ]

    print("Database status verification: PASS")
    print("Audit event verification: PASS")
    print("Automatic ingestion tracking test: PASS")


if __name__ == "__main__":
    main()
