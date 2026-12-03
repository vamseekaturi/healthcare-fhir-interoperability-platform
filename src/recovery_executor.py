
from pathlib import Path
import json

from check_recovery import search_by_identifier
from fhir_client import get_resource, FHIR_BASE_URL
from resource_mapping import record_mapping


ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = (
    ROOT / "output" / "unified_adt" / "pipeline_state.json"
)


def load_state():
    return json.loads(
        STATE_FILE.read_text(encoding="utf-8")
    )


def discover_resources(state):
    system = state["identifier_system"]

    patient_id = search_by_identifier(
        "Patient", system, state["patient_id"]
    )

    encounter_id = search_by_identifier(
        "Encounter", system, state["control_id"]
    )

    patient = get_resource("Patient", patient_id)
    encounter = get_resource("Encounter", encounter_id)

    expected = f"Patient/{patient_id}"

    if encounter["subject"]["reference"] not in (
        expected,
        f"{FHIR_BASE_URL}/{expected}"
    ):
        raise RuntimeError(
            "Encounter references the wrong Patient"
        )

    if patient.get("id") != patient_id:
        raise RuntimeError("Patient ID mismatch")

    if encounter.get("id") != encounter_id:
        raise RuntimeError("Encounter ID mismatch")

    return {
        "Patient": patient_id,
        "Encounter": encounter_id
    }


def recover_failed_message(cursor, state, resources):
    message_id = state["message_id"]

    cursor.execute("""
        SELECT hl7_control_id, source_system,
               processing_status
        FROM hl7_messages
        WHERE message_id = %s
        FOR UPDATE NOWAIT
    """, (message_id,))

    row = cursor.fetchone()

    if row is None:
        raise RuntimeError("Message not found")

    control_id, source, status = row

    if control_id != state["control_id"]:
        raise RuntimeError("Control ID mismatch")

    if source != "UNIFIED_SYNTHETIC_PIPELINE":
        raise RuntimeError("Unexpected source system")

    if status != "FAILED":
        raise RuntimeError(
            "Recovery requires FAILED message status"
        )

    cursor.execute("""
        SELECT resource_type, fhir_resource_id
        FROM fhir_resource_mappings
        WHERE message_id = %s
    """, (message_id,))

    for resource_type, resource_id in cursor.fetchall():
        if resources.get(resource_type) != resource_id:
            raise RuntimeError("Conflicting resource mapping")

    cursor.execute("""
        UPDATE hl7_messages
        SET processing_status = 'PROCESSING',
            processed_at = NULL,
            error_message = NULL
        WHERE message_id = %s
    """, (message_id,))

    cursor.execute("""
        INSERT INTO pipeline_audit_logs (
            message_id, event_type,
            event_status, details
        )
        VALUES (
            %s, 'RECOVERY_STARTED',
            'PROCESSING',
            'Recovering existing FHIR resources'
        )
    """, (message_id,))

    for resource_type, resource_id in resources.items():
        record_mapping(
            cursor,
            message_id,
            resource_type,
            resource_id
        )

    cursor.execute("""
        UPDATE hl7_messages
        SET processing_status = 'COMPLETED',
            processed_at = CURRENT_TIMESTAMP,
            error_message = NULL
        WHERE message_id = %s
          AND processing_status = 'PROCESSING'
        RETURNING message_id
    """, (message_id,))

    if cursor.fetchone() is None:
        raise RuntimeError("Completion update failed")

    cursor.execute("""
        INSERT INTO pipeline_audit_logs (
            message_id, event_type,
            event_status, details
        )
        VALUES (
            %s, 'RECOVERY_COMPLETED',
            'SUCCESS',
            'FHIR references and mappings recovered'
        )
    """, (message_id,))
