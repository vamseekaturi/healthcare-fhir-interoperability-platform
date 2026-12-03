
from uuid import uuid4

from ingestion_tracker import connect_db
from resource_mapping import record_mapping


def main():
    control_id = "MAPPING-TEST-" + uuid4().hex[:8]
    test_resource_id = str(uuid4())

    conn = connect_db()

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                INSERT INTO hl7_messages (
                    hl7_control_id,
                    message_type,
                    source_system
                )
                VALUES (%s, 'ADT^A01', 'MAPPING_TEST')
                RETURNING message_id
            """, (control_id,))

            message_id = cursor.fetchone()[0]

            first_id = record_mapping(
                cursor,
                message_id,
                "Patient",
                test_resource_id,
                "SYNTHETIC-TEST"
            )

            second_id = record_mapping(
                cursor,
                message_id,
                "Patient",
                test_resource_id,
                "SYNTHETIC-TEST"
            )

            assert first_id == second_id

            cursor.execute("""
                SELECT COUNT(*)
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            assert cursor.fetchone()[0] == 1

            cursor.execute("""
                SELECT COUNT(*)
                FROM pipeline_audit_logs
                WHERE message_id = %s
                  AND event_type = 'FHIR_RESOURCE_MAPPED'
            """, (message_id,))

            assert cursor.fetchone()[0] == 1

            print("Resource mapping creation: PASS")
            print("Duplicate mapping prevention: PASS")
            print("Audit event creation: PASS")

    finally:
        # Roll back synthetic test records.
        conn.rollback()
        conn.close()

    print("\nResource mapping test: PASS")


if __name__ == "__main__":
    main()
