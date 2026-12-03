
from pathlib import Path
import json

from ingestion_tracker import connect_db
from retry_control import claim_retry
from resource_mapping import record_mapping
from fhir_client import get_resource, FHIR_BASE_URL


ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = (
    ROOT / "output" / "unified_oru" / "sync_state.json"
)


def matches_reference(reference, kind, resource_id):
    relative = f"{kind}/{resource_id}"

    return reference in (
        relative,
        f"{FHIR_BASE_URL.rstrip('/')}/{relative}"
    )


def load_expected():
    state = json.loads(
        STATE_FILE.read_text(encoding="utf-8")
    )

    if not state.get("completed"):
        raise RuntimeError("ORU pipeline is not completed")

    if len(state["observation_ids"]) != 2:
        raise RuntimeError("Expected two Observations")

    control_id = state["control_id"]

    return state, {
        (
            "Observation",
            f"{control_id}-OBX-1"
        ): state["observation_ids"][0],

        (
            "Observation",
            f"{control_id}-OBX-2"
        ): state["observation_ids"][1],

        (
            "DiagnosticReport",
            f"{control_id}-REPORT"
        ): state["diagnostic_report_id"]
    }


def read_mappings(cursor, message_id):
    cursor.execute("""
        SELECT resource_type,
               source_identifier,
               fhir_resource_id
        FROM fhir_resource_mappings
        WHERE message_id = %s
    """, (message_id,))

    rows = cursor.fetchall()

    mappings = {
        (kind, source): resource_id
        for kind, source, resource_id in rows
    }

    if len(mappings) != len(rows):
        raise RuntimeError("Duplicate mapping keys")

    return mappings


def verify_firely(state, expected):
    print("Verifying existing Firely resources...")

    observations = []

    for index in (1, 2):
        key = (
            "Observation",
            f"{state['control_id']}-OBX-{index}"
        )

        resource_id = expected[key]

        resource = get_resource(
            "Observation", resource_id
        )

        if resource.get("id") != resource_id:
            raise RuntimeError("Observation ID mismatch")

        if not any(
            identifier.get("system")
            == state["identifier_system"]
            and identifier.get("value") == key[1]
            for identifier in resource.get("identifier", [])
        ):
            raise RuntimeError(
                "Observation identifier mismatch"
            )

        if not matches_reference(
            resource.get("subject", {}).get("reference"),
            "Patient",
            state["patient_id"]
        ):
            raise RuntimeError(
                "Observation Patient reference mismatch"
            )

        observations.append(resource_id)

    print("Both Firely Observations: VERIFIED")

    report_key = (
        "DiagnosticReport",
        f"{state['control_id']}-REPORT"
    )

    report_id = expected[report_key]
    report = get_resource(
        "DiagnosticReport", report_id
    )

    if not any(
        identifier.get("system")
        == state["identifier_system"]
        and identifier.get("value") == report_key[1]
        for identifier in report.get("identifier", [])
    ):
        raise RuntimeError(
            "DiagnosticReport identifier mismatch"
        )

    if not matches_reference(
        report.get("subject", {}).get("reference"),
        "Patient",
        state["patient_id"]
    ):
        raise RuntimeError(
            "DiagnosticReport Patient reference mismatch"
        )

    references = [
        item.get("reference")
        for item in report.get("result", [])
    ]

    if len(references) != 2:
        raise RuntimeError(
            "Expected two DiagnosticReport references"
        )

    for observation_id in observations:
        if not any(
            matches_reference(
                ref, "Observation", observation_id
            )
            for ref in references
        ):
            raise RuntimeError(
                "DiagnosticReport Observation link missing"
            )

    print("DiagnosticReport references: VERIFIED")


def main():
    print("Starting ORU partial recovery test...\n")

    state, expected = load_expected()
    message_id = state["message_id"]

    verify_firely(state, expected)

    missing_key = (
        "Observation",
        f"{state['control_id']}-OBX-2"
    )

    conn = connect_db()

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
                  AND hl7_control_id = %s
                  AND source_system = %s
                FOR UPDATE
            """, (
                message_id,
                state["control_id"],
                "UNIFIED_ORU_SYNTHETIC_PIPELINE"
            ))

            row = cursor.fetchone()

            if row is None or row[0] != "COMPLETED":
                raise RuntimeError(
                    "Original completed message missing"
                )

            original = read_mappings(
                cursor, message_id
            )

            if original != expected:
                raise RuntimeError(
                    "Original mappings do not match Firely"
                )

            print("Original PostgreSQL mappings: PASS")

            cursor.execute("""
                UPDATE hl7_messages
                SET processing_status = 'FAILED',
                    error_message = 'Simulated ORU failure'
                WHERE message_id = %s
            """, (message_id,))

            cursor.execute("""
                DELETE FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = %s
                  AND source_identifier = %s
            """, (
                message_id,
                missing_key[0],
                missing_key[1]
            ))

            if cursor.rowcount != 1:
                raise RuntimeError(
                    "Expected exactly one deleted mapping"
                )

            partial = read_mappings(
                cursor, message_id
            )

            expected_partial = dict(expected)
            del expected_partial[missing_key]

            if partial != expected_partial:
                raise RuntimeError(
                    "Unexpected partial mapping state"
                )

            print("Missing Observation mapping simulated: PASS")

            claim_retry(cursor, message_id)

            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            if cursor.fetchone()[0] != "PROCESSING":
                raise RuntimeError(
                    "Retry transition failed"
                )

            print("FAILED to PROCESSING retry: PASS")

            record_mapping(
                cursor,
                message_id,
                missing_key[0],
                expected[missing_key],
                source_identifier=missing_key[1]
            )

            restored = read_mappings(
                cursor, message_id
            )

            if restored != expected:
                raise RuntimeError(
                    "Restored mappings do not match"
                )

            print("Missing Observation mapping restored: PASS")
            print("Existing mappings preserved: PASS")

            cursor.execute("""
                UPDATE hl7_messages
                SET processing_status = 'COMPLETED',
                    error_message = NULL
                WHERE message_id = %s
                  AND processing_status = 'PROCESSING'
            """, (message_id,))

            if cursor.rowcount != 1:
                raise RuntimeError(
                    "Completion transition failed"
                )

            print("Recovery completion: PASS")

    finally:
        conn.rollback()
        conn.close()
        print("Test transaction rolled back")

    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT processing_status
                FROM hl7_messages
                WHERE message_id = %s
            """, (message_id,))

            if cursor.fetchone()[0] != "COMPLETED":
                raise RuntimeError(
                    "Original message status changed"
                )

            if read_mappings(cursor, message_id) != expected:
                raise RuntimeError(
                    "Original database mappings changed"
                )

    print("Original database state preserved: PASS")
    print("\nORU partial recovery test: PASS")


if __name__ == "__main__":
    main()
