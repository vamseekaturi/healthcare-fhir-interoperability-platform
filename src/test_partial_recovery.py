
from ingestion_tracker import connect_db
from recovery_executor import (
    load_state,
    discover_resources,
    recover_failed_message
)


def main():
    print("Starting partial recovery test...\n")

    state = load_state()
    resources = discover_resources(state)
    message_id = state["message_id"]

    print("Existing Firely resources: FOUND")

    conn = connect_db()

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
                FOR UPDATE
            """, (message_id,))

            row = cursor.fetchone()

            if row is None or row[0] != "COMPLETED":
                raise RuntimeError(
                    "Expected original COMPLETED message"
                )

            cursor.execute("""
                SELECT mapping_id, fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = 'Patient'
            """, (message_id,))

            original_patient = cursor.fetchone()

            if original_patient is None:
                raise RuntimeError(
                    "Original Patient mapping missing"
                )

            if original_patient[1] != resources["Patient"]:
                raise RuntimeError(
                    "Patient mapping does not match Firely"
                )

            print("Existing Patient mapping: PASS")

            cursor.execute("""
                UPDATE hl7_messages
                SET processing_status = 'FAILED',
                    error_message = 'Simulated partial failure'
                WHERE message_id = %s
            """, (message_id,))

            cursor.execute("""
                DELETE FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = 'Encounter'
            """, (message_id,))

            cursor.execute("""
                SELECT resource_type, fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            partial = dict(cursor.fetchall())

            if partial != {
                "Patient": resources["Patient"]
            }:
                raise RuntimeError(
                    "Partial recovery simulation failed"
                )

            print("Partial mapping failure simulated: PASS")

            recover_failed_message(
                cursor,
                state,
                resources
            )

            cursor.execute("""
                SELECT mapping_id, fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = 'Patient'
            """, (message_id,))

            patient_after = cursor.fetchone()

            if patient_after != original_patient:
                raise RuntimeError(
                    "Existing Patient mapping was changed"
                )

            print("Existing Patient mapping preserved: PASS")

            cursor.execute("""
                SELECT resource_type, fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            restored_rows = cursor.fetchall()

            if len(restored_rows) != 2:
                raise RuntimeError(
                    "Incorrect number of mappings"
                )

            if dict(restored_rows) != resources:
                raise RuntimeError(
                    "Recovered mapping IDs do not match Firely"
                )

            print("Missing Encounter mapping recovered: PASS")

            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            if cursor.fetchone()[0] != "COMPLETED":
                raise RuntimeError(
                    "Message did not return to COMPLETED"
                )

            print("Processing status COMPLETED: PASS")

    finally:
        conn.rollback()
        conn.close()
        print("Test transaction rolled back")

    with connect_db() as verify_conn:
        with verify_conn.cursor() as cursor:
            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            if cursor.fetchone()[0] != "COMPLETED":
                raise RuntimeError(
                    "Original message status not preserved"
                )

            cursor.execute("""
                SELECT resource_type, fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            rows = cursor.fetchall()

            if len(rows) != 2 or dict(rows) != resources:
                raise RuntimeError(
                    "Original mappings not preserved"
                )

    print("Original database state preserved: PASS")
    print("\nPartial recovery test: PASS")


if __name__ == "__main__":
    main()
