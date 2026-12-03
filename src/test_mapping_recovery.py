
from pathlib import Path
import json

from ingestion_tracker import connect_db
from check_recovery import search_by_identifier
from resource_mapping import record_mapping


ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = (
    ROOT / "output" / "unified_adt" / "pipeline_state.json"
)


def main():
    state = json.loads(
        STATE_FILE.read_text(encoding="utf-8")
    )

    message_id = state["message_id"]
    system = state["identifier_system"]

    print("Starting missing-mapping recovery test...\n")

    patient_id = search_by_identifier(
        "Patient",
        system,
        state["patient_id"]
    )

    assert patient_id == state["server_patient_id"]

    print("Firely Patient lookup: PASS")

    conn = connect_db()

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT mapping_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = 'Patient'
                  AND fhir_resource_id = %s
            """, (message_id, patient_id))

            original = cursor.fetchone()

            if original is None:
                raise RuntimeError(
                    "Original Patient mapping missing"
                )

            print("Original PostgreSQL mapping: FOUND")

            cursor.execute("""
                DELETE FROM fhir_resource_mappings
                WHERE mapping_id = %s
            """, (original[0],))

            print("Simulated missing Patient mapping")

            cursor.execute("""
                SELECT COUNT(*)
                FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = 'Patient'
            """, (message_id,))

            assert cursor.fetchone()[0] == 0

            print("Missing mapping detected: PASS")

            record_mapping(
                cursor,
                message_id,
                "Patient",
                patient_id
            )

            cursor.execute("""
                SELECT COUNT(*)
                FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = 'Patient'
                  AND fhir_resource_id = %s
            """, (message_id, patient_id))

            assert cursor.fetchone()[0] == 1

            print("Patient mapping repaired: PASS")

    finally:
        conn.rollback()
        conn.close()
        print("Test transaction rolled back")

    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT COUNT(*)
                FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = 'Patient'
                  AND fhir_resource_id = %s
            """, (message_id, patient_id))

            assert cursor.fetchone()[0] == 1

            cursor.execute("""
                SELECT COUNT(*)
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            assert cursor.fetchone()[0] == 2

    print("Original database state preserved: PASS")
    print("\nMissing-mapping recovery test: PASS")


if __name__ == "__main__":
    main()
