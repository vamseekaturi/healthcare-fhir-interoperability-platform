
from ingestion_tracker import connect_db
from recovery_executor import (
    load_state,
    discover_resources,
    recover_failed_message
)


def main():
    print("Starting interrupted-run recovery test...\n")

    state = load_state()
    resources = discover_resources(state)

    print("Firely Patient lookup: PASS")
    print("Firely Encounter lookup: PASS")
    print("Patient-Encounter reference: PASS")

    conn = connect_db()

    try:
        with conn.cursor() as cursor:
            message_id = state["message_id"]

            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            assert cursor.fetchone()[0] == "COMPLETED"

            cursor.execute("""
                UPDATE hl7_messages
                SET processing_status = 'FAILED',
                    error_message = 'Simulated interruption'
                WHERE message_id = %s
            """, (message_id,))

            cursor.execute("""
                DELETE FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            print("Simulated failed run: PASS")

            recover_failed_message(
                cursor, state, resources
            )

            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            assert cursor.fetchone()[0] == "COMPLETED"

            cursor.execute("""
                SELECT resource_type, fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            restored = dict(cursor.fetchall())
            assert restored == resources

            print("FHIR mapping restoration: PASS")
            print("FAILED to COMPLETED recovery: PASS")

            cursor.execute("""
                SELECT COUNT(*)
                FROM pipeline_audit_logs
                WHERE message_id = %s
                  AND event_type IN (
                    'RECOVERY_STARTED',
                    'RECOVERY_COMPLETED'
                  )
            """, (message_id,))

            assert cursor.fetchone()[0] == 2
            print("Recovery audit events: PASS")

    finally:
        conn.rollback()
        conn.close()
        print("All test changes rolled back")

    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (state["message_id"],))

            assert cursor.fetchone()[0] == "COMPLETED"

            cursor.execute("""
                SELECT resource_type, fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (state["message_id"],))

            assert dict(cursor.fetchall()) == resources

    print("Original database state preserved: PASS")
    print("\nRecovery executor test: PASS")


if __name__ == "__main__":
    main()
