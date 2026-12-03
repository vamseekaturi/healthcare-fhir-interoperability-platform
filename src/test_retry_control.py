
from uuid import uuid4

from ingestion_tracker import connect_db
from retry_control import claim_retry


def main():
    print("Starting retry recovery tests...\n")

    conn = connect_db()

    try:
        with conn.cursor() as cursor:
            control_id = "RETRY-" + uuid4().hex[:10]

            cursor.execute("""
                INSERT INTO hl7_messages (
                    hl7_control_id,
                    message_type,
                    source_system,
                    processing_status
                )
                VALUES (
                    %s, 'ADT^A01',
                    'RETRY_TEST', 'FAILED'
                )
                RETURNING message_id
            """, (control_id,))

            message_id = cursor.fetchone()[0]

            claimed_id = claim_retry(
                cursor, message_id
            )

            assert claimed_id == message_id

            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            assert cursor.fetchone()[0] == "PROCESSING"

            print("FAILED to PROCESSING: PASS")

            cursor.execute("""
                SELECT COUNT(*)
                FROM pipeline_audit_logs
                WHERE message_id = %s
                  AND event_type = 'RETRY_STARTED'
            """, (message_id,))

            assert cursor.fetchone()[0] == 1

            print("Retry audit event: PASS")

            try:
                claim_retry(cursor, message_id)
            except ValueError:
                print("Duplicate retry rejected: PASS")
            else:
                raise AssertionError(
                    "Duplicate retry was allowed"
                )

            cursor.execute("""
                UPDATE hl7_messages
                SET processing_status = 'COMPLETED'
                WHERE message_id = %s
            """, (message_id,))

            try:
                claim_retry(cursor, message_id)
            except ValueError:
                print("Completed retry rejected: PASS")
            else:
                raise AssertionError(
                    "Completed retry was allowed"
                )

    finally:
        conn.rollback()
        conn.close()
        print("Test changes rolled back")

    print("\nRetry control tests: PASS")


if __name__ == "__main__":
    main()
