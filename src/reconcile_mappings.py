
from pathlib import Path
import json
import sys

from check_recovery import search_by_identifier
from ingestion_tracker import connect_db
from resource_mapping import record_mapping
from fhir_client import get_resource, FHIR_BASE_URL


ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = (
    ROOT / "output" / "unified_adt" / "pipeline_state.json"
)


def main():
    repair = "--repair" in sys.argv

    if not STATE_FILE.exists():
        raise FileNotFoundError("Pipeline state file missing")

    state = json.loads(
        STATE_FILE.read_text(encoding="utf-8")
    )

    message_id = state["message_id"]
    system = state["identifier_system"]

    print("Starting FHIR-PostgreSQL reconciliation...")

    patient_id = search_by_identifier(
        "Patient",
        system,
        state["patient_id"]
    )

    encounter_id = search_by_identifier(
        "Encounter",
        system,
        state["control_id"]
    )

    patient = get_resource("Patient", patient_id)
    encounter = get_resource("Encounter", encounter_id)

    expected_reference = f"Patient/{patient_id}"

    if encounter["subject"]["reference"] not in (
        expected_reference,
        f"{FHIR_BASE_URL}/{expected_reference}"
    ):
        raise RuntimeError("Encounter reference mismatch")

    print("Firely resource lookup: PASS")
    print("Patient-Encounter relationship: PASS")

    expected = {
        "Patient": patient_id,
        "Encounter": encounter_id
    }

    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            row = cursor.fetchone()

            if row is None or row[0] != "COMPLETED":
                raise RuntimeError(
                    "Expected a completed HL7 message"
                )

            cursor.execute("""
                SELECT resource_type, fhir_resource_id,
                       fhir_server_url
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            rows = cursor.fetchall()
            existing = {}

            for kind, resource_id, server_url in rows:
                if kind in existing:
                    raise RuntimeError(
                        f"Multiple mappings for {kind}"
                    )

                if server_url.rstrip("/") != FHIR_BASE_URL:
                    raise RuntimeError(
                        f"Unexpected FHIR server for {kind}"
                    )

                existing[kind] = resource_id

            missing = []

            for kind, resource_id in expected.items():
                saved_id = existing.get(kind)

                if saved_id is None:
                    missing.append(kind)
                    print(f"{kind} mapping: MISSING")

                elif saved_id == resource_id:
                    print(f"{kind} mapping: PASS")

                else:
                    raise RuntimeError(
                        f"{kind} mapping ID conflict"
                    )

            unexpected = set(existing) - set(expected)

            if unexpected:
                raise RuntimeError(
                    f"Unexpected mappings: {unexpected}"
                )

            if not missing:
                print("\nAll mappings are consistent.")

            elif not repair:
                print("\nDRY RUN: Missing mappings detected.")
                print("Run with --repair to restore them.")

            else:
                for kind in missing:
                    record_mapping(
                        cursor,
                        message_id,
                        kind,
                        expected[kind]
                    )

                    print(f"{kind} mapping: REPAIRED")

    print("\nReconciliation completed.")

    if not repair:
        print("No database changes requested.")


if __name__ == "__main__":
    main()
