import re
from quality_gate import parse_with_quality_gate
from pathlib import Path
from uuid import uuid4
from hashlib import sha256
from functools import partial
from quality_event_store import record_quality_event
import json
import os
import sys
import subprocess

def parse_validated_adt(
    message,
    *,
    record_quality=False,
    hl7_control_id=None,
    run_id=None
):

    recorder = (
        partial(
            record_quality_event,
            source_system=SOURCE,
            hl7_control_id=hl7_control_id,
            run_id=run_id
        )
        if record_quality
        else None
    )

    parsed = parse_with_quality_gate(
        message,
        expected_type="ADT^A01",
        parser=parse_hl7,
        event_recorder=recorder
    )

    print("Clinical data quality: PASS")

    return parsed

from transform_adt import (
    read_hl7,
    parse_hl7,
    convert_patient,
    convert_encounter
)
from conditional_fhir import conditional_create
from fhir_client import get_resource, FHIR_BASE_URL
from ingestion_tracker import (
    register_message,
    update_status,
    connect_db
)
from resource_mapping import record_mapping
from retry_control import claim_retry


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output" / "unified_adt"
VALIDATOR = ROOT / "tools" / "validator_cli.jar"
SOURCE = "UNIFIED_SYNTHETIC_PIPELINE"


def state_path(test_mode, run_id=None):

    prefix = (
        "recovery_test_state"
        if test_mode
        else "pipeline_state"
    )

    if run_id is not None:

        if not re.fullmatch(
            r"[a-z0-9][a-z0-9_-]{0,63}",
            run_id
        ):
            raise ValueError("Invalid run ID")

        prefix += f"_{run_id}"

    return OUTPUT / f"{prefix}.json"


def save_state(state, path):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(state, indent=4),
        encoding="utf-8"
    )
    os.replace(temporary, path)


def load_state(path):
    if path.exists():
        return json.loads(
            path.read_text(encoding="utf-8")
        )

    run_uuid = str(uuid4())

    state = {
        "control_id": "AUTO-" + run_uuid[:12],
        "patient_id": "test-" + run_uuid[:12],
        "identifier_system": "urn:uuid:" + run_uuid,
        "completed": False
    }

    save_state(state, path)
    return state


def build_resources(
    state,
    *,
    record_quality=False,
    run_id=None
):
    message = read_hl7(
        ROOT / "hl7" / "samples" / "adt_a01.hl7"
    )

    updated = []

    for line in message.splitlines():
        if not line.strip():
            continue

        fields = line.split("|")

        if fields[0] == "MSH":
            fields[9] = state["control_id"]

        elif fields[0] == "PID":
            fields[3] = (
                state["patient_id"]
                + "^^^MAIN_HOSPITAL^MR"
            )
            fields[5] = "SYNTHETIC^PATIENT"
            fields[7] = "20000101"
            fields[8] = "U"
            fields[11] = (
                "1 TEST STREET^^TEST CITY^GA^00000^USA"
            )

        elif fields[0] == "PV1" and len(fields) > 7:
            fields[7] = "DTEST1^SYNTHETIC^DOCTOR"

        updated.append("|".join(fields))

    segments = parse_validated_adt(
        "\r".join(updated),
        record_quality=record_quality,
        hl7_control_id=state["control_id"],
        run_id=run_id
    )

    patient = convert_patient(segments)
    patient["id"] = state["patient_id"]
    patient["identifier"] = [{
        "system": state["identifier_system"],
        "value": state["patient_id"]
    }]

    encounter = convert_encounter(segments, patient)
    encounter["id"] = (
        "enc-" + state["control_id"].lower()
    )
    encounter["identifier"] = [{
        "system": state["identifier_system"],
        "value": state["control_id"]
    }]

    return patient, encounter


def validate_resource(resource, filename):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / filename

    path.write_text(
        json.dumps(resource, indent=4),
        encoding="utf-8"
    )

    result = subprocess.run(
        [
            "java", "-jar", str(VALIDATOR),
            str(path), "-version", "4.0.1"
        ],
        capture_output=True,
        text=True,
        timeout=240
    )

    report = result.stdout + result.stderr

    if (
        result.returncode != 0
        or "Success: 0 errors, 0 warnings" not in report
    ):
        raise RuntimeError(
            f"{filename} validation failed:\n"
            + report[-2000:]
        )

    print(f"{filename}: VALIDATED")


def reference_matches(actual, kind, resource_id):
    relative = f"{kind}/{resource_id}"

    return actual in (
        relative,
        f"{FHIR_BASE_URL.rstrip('/')}/{relative}"
    )


def verify_identifier(resource, system, value):
    return any(
        item.get("system") == system
        and item.get("value") == value
        for item in resource.get("identifier", [])
    )


def verify_resources(state, patient_id, encounter_id):
    patient = get_resource("Patient", patient_id)
    encounter = get_resource("Encounter", encounter_id)

    if patient.get("id") != patient_id:
        raise RuntimeError("Patient ID verification failed")

    if encounter.get("id") != encounter_id:
        raise RuntimeError("Encounter ID verification failed")

    if not verify_identifier(
        patient,
        state["identifier_system"],
        state["patient_id"]
    ):
        raise RuntimeError("Patient identifier mismatch")

    if not verify_identifier(
        encounter,
        state["identifier_system"],
        state["control_id"]
    ):
        raise RuntimeError("Encounter identifier mismatch")

    actual = encounter.get(
        "subject", {}
    ).get("reference")

    if not reference_matches(
        actual, "Patient", patient_id
    ):
        raise RuntimeError(
            "Encounter references the wrong Patient"
        )

    print("Firely resource verification: PASS")
    print("Patient-Encounter relationship: PASS")


def mapping_rows(message_id):
    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT resource_type, fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))
            return cursor.fetchall()


def save_mapping_safe(message_id, kind, resource_id):
    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = %s
            """, (message_id, kind))

            existing = cursor.fetchall()

            if len(existing) > 1:
                raise RuntimeError(
                    f"Multiple {kind} mappings found"
                )

            if existing:
                if existing[0][0] != resource_id:
                    raise RuntimeError(
                        f"Conflicting {kind} mapping"
                    )
                print(f"{kind} mapping: REUSED")
                return

            record_mapping(
                cursor,
                message_id,
                kind,
                resource_id
            )

            print(f"{kind} mapping: SAVED")


def verify_mappings(message_id, expected):
    rows = mapping_rows(message_id)

    if len(rows) != len(expected):
        raise RuntimeError(
            "Incorrect number of PostgreSQL mappings"
        )

    if dict(rows) != expected:
        raise RuntimeError(
            "PostgreSQL resource mappings mismatch"
        )

    print("PostgreSQL mappings: PASS")


def lookup_message(control_id):
    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT message_id, processing_status
                FROM hl7_messages
                WHERE source_system = %s
                  AND hl7_control_id = %s
            """, (SOURCE, control_id))
            rows = cursor.fetchall()

    if len(rows) > 1:
        raise RuntimeError(
            "Duplicate HL7 tracking records detected"
        )

    return rows[0] if rows else None


def acquire_lock(conn, control_id):
    digest = sha256(
        (SOURCE + ":" + control_id).encode()
    ).digest()

    lock_key = int.from_bytes(
        digest[:8],
        byteorder="big",
        signed=True
    )

    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_lock(%s)",
            (lock_key,)
        )
        locked = cursor.fetchone()[0]

    conn.commit()

    if not locked:
        raise RuntimeError(
            "Another updated pipeline worker "
            "owns this HL7 control ID"
        )

    return lock_key


def release_lock(conn, lock_key):
    try:
        conn.rollback()
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(%s)",
                (lock_key,)
            )
        conn.commit()
    finally:
        conn.close()


def prepare_message(state, path, resume):
    existing = lookup_message(state["control_id"])

    if existing is None:
        if resume:
            raise RuntimeError(
                "No existing message to resume"
            )

        message_id = register_message(
            state["control_id"],
            "ADT^A01",
            SOURCE
        )

        state["message_id"] = message_id
        save_state(state, path)

        update_status(message_id, "PROCESSING")

        print("New PostgreSQL message:", message_id)
        return message_id, False

    message_id, status = existing

    if (
        "message_id" in state
        and state["message_id"] != message_id
    ):
        raise RuntimeError(
            "Local state and PostgreSQL ID conflict"
        )

    state["message_id"] = message_id
    save_state(state, path)

    if status == "COMPLETED":
        print("PostgreSQL message already COMPLETED")
        return message_id, True

    if status == "RECEIVED":
        update_status(message_id, "PROCESSING")
        print("Resumed RECEIVED message:", message_id)
        return message_id, False

    if status == "FAILED":
        if not resume:
            raise RuntimeError(
                "Message FAILED. Inspect the failure, "
                "then run with --execute --resume"
            )

        with connect_db() as conn:
            with conn.cursor() as cursor:
                claim_retry(cursor, message_id)

        print("FAILED message claimed for retry")
        return message_id, False

    if status == "PROCESSING":
        if not resume:
            raise RuntimeError(
                "Message is PROCESSING. Confirm the "
                "previous worker has stopped, then "
                "run with --execute --resume"
            )

        with connect_db() as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT processing_status
                    FROM hl7_messages
                    WHERE message_id = %s
                    FOR UPDATE NOWAIT
                """, (message_id,))

                if cursor.fetchone()[0] != "PROCESSING":
                    raise RuntimeError(
                        "Processing status changed"
                    )

                cursor.execute("""
                    INSERT INTO pipeline_audit_logs (
                        message_id,
                        event_type,
                        event_status,
                        details
                    )
                    VALUES (
                        %s,
                        'RECOVERY_RESUMED',
                        'PROCESSING',
                        'Operator-approved interrupted run'
                    )
                """, (message_id,))

        print("Interrupted PROCESSING run resumed")
        return message_id, False

    raise RuntimeError(f"Unknown status: {status}")


def complete_state(
    state, path, message_id, patient_id, encounter_id
):
    state["message_id"] = message_id
    state["server_patient_id"] = patient_id
    state["server_encounter_id"] = encounter_id
    state["completed"] = True
    save_state(state, path)


def main():
    raw_args = sys.argv[1:]

    run_id_args = [
        arg.split("=", 1)[1]
        for arg in raw_args
        if arg.startswith("--run-id=")
    ]

    if len(run_id_args) > 1:
        raise ValueError("Only one run ID is allowed")

    run_id = run_id_args[0] if run_id_args else None

    args = {
        arg for arg in raw_args
        if not arg.startswith("--run-id=")
    }

    allowed = {
        "--execute",
        "--resume",
        "--recovery-test",
        "--simulate-crash-after-patient"
    }

    unknown = args - allowed

    if unknown:
        raise ValueError(f"Unknown arguments: {unknown}")

    execute = "--execute" in args
    resume = "--resume" in args
    test_mode = "--recovery-test" in args
    crash = "--simulate-crash-after-patient" in args

    if (resume or crash) and not execute:
        raise ValueError(
            "--resume and simulated crash require --execute"
        )

    if crash and not test_mode:
        raise ValueError(
            "Simulated crash is allowed only "
            "with --recovery-test"
        )

    if crash and resume:
        raise ValueError(
            "Crash injection is not allowed during recovery"
        )

    path = state_path(test_mode, run_id)

    if resume and not path.exists():
        raise ValueError(
            "Cannot resume a run that does not exist"
        )

    state = load_state(path)

    if execute and state.get("completed"):
        print("Pipeline already completed.")
        print("No new resources will be created.")
        return

    OUTPUT.mkdir(parents=True, exist_ok=True)

    print("Starting resumable ADT pipeline...")
    print("Control ID:", state["control_id"])
    print("Test mode:", test_mode)

    patient, encounter = build_resources(
        state,
        record_quality=execute,
        run_id=run_id
    )

    prefix = "recovery_test_" if test_mode else ""

    if run_id:
        prefix += f"{run_id}_"

    validate_resource(
        patient, prefix + "patient.json"
    )
    validate_resource(
        encounter, prefix + "encounter.json"
    )

    if not execute:
        print("\nDRY RUN: Validation passed.")
        print("No PostgreSQL or Firely writes performed.")
        return

    lock_conn = connect_db()
    lock_key = None
    message_id = None
    processing_started = False

    try:
        lock_key = acquire_lock(
            lock_conn, state["control_id"]
        )

        message_id, already_completed = prepare_message(
            state, path, resume
        )

        if already_completed:
            existing = mapping_rows(message_id)

            if len(existing) != 2:
                raise RuntimeError(
                    "Completed message mappings are incomplete"
                )

            resources = dict(existing)

            if set(resources) != {"Patient", "Encounter"}:
                raise RuntimeError(
                    "Unexpected completed resource mappings"
                )

            patient_id = resources["Patient"]
            encounter_id = resources["Encounter"]

            verify_resources(
                state, patient_id, encounter_id
            )
            verify_mappings(message_id, resources)

            complete_state(
                state, path, message_id,
                patient_id, encounter_id
            )

            print("Recovered completed local state: PASS")
            return

        processing_started = True

        patient_result = conditional_create(patient)
        patient_id = patient_result["resource_id"]

        saved_patient = get_resource(
            "Patient", patient_id
        )

        if not verify_identifier(
            saved_patient,
            state["identifier_system"],
            state["patient_id"]
        ):
            raise RuntimeError(
                "Returned Patient identifier mismatch"
            )

        if crash:
            print("\nSIMULATED PROCESS CRASH")
            print("Patient reached Firely.")
            print("Patient mapping has NOT been saved.")
            print("Original control ID is preserved.")
            raise SystemExit(42)

        save_mapping_safe(
            message_id, "Patient", patient_id
        )

        print(
            "Patient:",
            "CREATED" if patient_result["created"]
            else "REUSED"
        )

        encounter["subject"] = {
            "reference": f"Patient/{patient_id}"
        }

        encounter_result = conditional_create(encounter)
        encounter_id = encounter_result["resource_id"]

        save_mapping_safe(
            message_id, "Encounter", encounter_id
        )

        print(
            "Encounter:",
            "CREATED" if encounter_result["created"]
            else "REUSED"
        )

        verify_resources(
            state, patient_id, encounter_id
        )

        verify_mappings(
            message_id,
            {
                "Patient": patient_id,
                "Encounter": encounter_id
            }
        )

        update_status(
            message_id,
            "COMPLETED",
            "Resumable FHIR synchronization verified"
        )

        complete_state(
            state, path, message_id,
            patient_id, encounter_id
        )

        print("\nPostgreSQL tracking: COMPLETED")
        print("Resumable ADT pipeline: PASS")

    except Exception as error:
        if processing_started and message_id is not None:
            try:
                update_status(
                    message_id,
                    "FAILED",
                    f"{type(error).__name__}: {str(error)[:300]}"
                )
            except Exception as status_error:
                print(
                    "WARNING: Status update failed:",
                    status_error
                )
        raise

    finally:
        if lock_key is not None:
            release_lock(lock_conn, lock_key)
        else:
            lock_conn.close()


if __name__ == "__main__":
    main()
