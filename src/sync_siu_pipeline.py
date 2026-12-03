from pathlib import Path
from hashlib import sha256
from uuid import uuid4
import json
import os
import sys

from siu_resources import (
    SAMPLE,
    build_appointment,
    validate_appointment
)
from fhir_client import get_resource, FHIR_BASE_URL
from conditional_fhir import conditional_create
from ingestion_tracker import (
    connect_db,
    register_message,
    update_status
)
from resource_mapping import record_mapping
from retry_control import claim_retry


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output" / "unified_siu"
STATE_FILE = OUTPUT / "sync_state.json"
REF_FILE = OUTPUT / "verified_participants.json"

ADT_STATE_FILE = (
    ROOT / "output" / "unified_adt"
    / "recovery_test_state.json"
)

SOURCE = "UNIFIED_SIU_SYNTHETIC_PIPELINE"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(state):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    temp = STATE_FILE.with_suffix(".tmp")

    temp.write_text(
        json.dumps(state, indent=4),
        encoding="utf-8"
    )

    os.replace(temp, STATE_FILE)


def load_state(adt_state, test_mode=False, test_run=1):
    if test_mode:
        suffix = (
            "-SIU-RECOVERY-2"
            if test_run == 2
            else "-SIU-RECOVERY"
        )
    else:
        suffix = "-SIU"

    expected_control = adt_state["control_id"] + suffix

    if STATE_FILE.exists():
        state = read_json(STATE_FILE)
    else:
        state = {
            "control_id": expected_control,
            "identifier_system": (
                "urn:uuid:" + str(uuid4())
            ),
            "completed": False
        }
        save_state(state)

    if state["control_id"] != expected_control:
        raise RuntimeError("SIU control ID mismatch")

    return state


def reference_matches(actual, expected):
    return actual in (
        expected,
        FHIR_BASE_URL.rstrip("/") + "/" + expected
    )


def verify_appointment(resource, state, key, refs):
    if resource.get("resourceType") != "Appointment":
        raise RuntimeError("Unexpected resource type")

    identifiers = resource.get("identifier", [])

    if not any(
        item.get("system") == state["identifier_system"]
        and item.get("value") == key
        for item in identifiers
    ):
        raise RuntimeError("Appointment identifier mismatch")

    participants = resource.get("participant", [])

    expected = [
        refs["patient_reference"],
        refs["practitioner_reference"],
        refs["location_reference"]
    ]

    if len(participants) != len(expected):
        raise RuntimeError("Incorrect participant count")

    for reference in expected:
        matches = sum(
            reference_matches(
                item.get("actor", {}).get("reference"),
                reference
            )
            for item in participants
        )

        if matches != 1:
            raise RuntimeError(
                f"Appointment participant mismatch: {reference}"
            )

    print("Appointment participants: VERIFIED")


def verify_mapping(message_id, key, resource_id):
    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT resource_type,
                       source_identifier,
                       fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
            """, (message_id,))

            rows = cursor.fetchall()

    if rows != [("Appointment", key, resource_id)]:
        raise RuntimeError(
            "PostgreSQL Appointment mapping mismatch"
        )

    print("PostgreSQL Appointment mapping: PASS")


def save_mapping(message_id, key, resource_id):
    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT resource_type,
                       source_identifier,
                       fhir_resource_id
                FROM fhir_resource_mappings
                WHERE message_id = %s
                FOR UPDATE
            """, (message_id,))

            rows = cursor.fetchall()

            expected = ("Appointment", key, resource_id)

            if rows:
                if rows != [expected]:
                    raise RuntimeError(
                        "Conflicting Appointment mapping"
                    )

                print("Appointment mapping: REUSED")
                return

            record_mapping(
                cursor,
                message_id,
                "Appointment",
                resource_id,
                source_identifier=key
            )

            print("Appointment mapping: SAVED")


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
        raise RuntimeError("Duplicate message records")

    return rows[0] if rows else None


def prepare_message(state, resume):
    existing = lookup_message(state["control_id"])

    if existing is None:
        if resume:
            raise RuntimeError("No SIU message to resume")

        message_id = register_message(
            state["control_id"],
            "SIU^S12",
            SOURCE
        )

        state["message_id"] = message_id
        save_state(state)

        update_status(message_id, "PROCESSING")
        print("New SIU message:", message_id)

        return message_id, False

    message_id, status = existing

    if (
        state.get("message_id") is not None
        and state["message_id"] != message_id
    ):
        raise RuntimeError("Message ID conflict")

    state["message_id"] = message_id
    save_state(state)

    if status == "COMPLETED":
        return message_id, True

    if not resume:
        raise RuntimeError(
            f"Message is {status}. "
            "Investigate before using --resume."
        )

    if status == "FAILED":
        with connect_db() as conn:
            with conn.cursor() as cursor:
                claim_retry(cursor, message_id)

        print("FAILED message claimed for retry")

    elif status == "RECEIVED":
        update_status(message_id, "PROCESSING")
        print("RECEIVED message resumed")

    elif status == "PROCESSING":
        with connect_db() as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT processing_status
                    FROM hl7_messages
                    WHERE message_id = %s
                    FOR UPDATE NOWAIT
                """, (message_id,))

                row = cursor.fetchone()

                if not row or row[0] != "PROCESSING":
                    raise RuntimeError("Message state changed")

                cursor.execute("""
                    INSERT INTO pipeline_audit_logs (
                        message_id,
                        event_type,
                        event_status,
                        details
                    )
                    VALUES (
                        %s,
                        'SIU_RECOVERY_RESUMED',
                        'PROCESSING',
                        'Operator-approved SIU recovery'
                    )
                """, (message_id,))

        print("Interrupted SIU message resumed")

    else:
        raise RuntimeError(
            f"Unsupported status: {status}"
        )

    return message_id, False


def main():
    global STATE_FILE

    args = set(sys.argv[1:])

    allowed = {
    "--execute",
    "--resume",
    "--recovery-test",
    "--recovery-test-2",
    "--simulate-crash-after-appointment"
}
    if args - allowed:
        raise ValueError("Unknown command-line option")

    execute = "--execute" in args
    resume = "--resume" in args
    test_mode = (
    "--recovery-test" in args
    or "--recovery-test-2" in args
)

    test_run = 2 if "--recovery-test-2" in args else 1

    if (
    "--recovery-test" in args
    and "--recovery-test-2" in args
    ):
        raise ValueError("Choose only one recovery test mode")

    crash = "--simulate-crash-after-appointment" in args

    if resume and not execute:
        raise ValueError("--resume requires --execute")

    if crash and not (execute and test_mode):
        raise ValueError(
            "Crash simulation requires --execute --recovery-test"
        )

    if crash and resume:
        raise ValueError(
            "Cannot inject a crash while resuming"
        )

    if test_mode:
        filename = (
            "recovery_test_2_state.json"
            if test_run == 2
            else "recovery_test_state.json"
        )

        STATE_FILE = OUTPUT / filename

    if resume and not execute:
        raise ValueError("--resume requires --execute")

    print("Starting unified SIU pipeline...\n")

    adt_state_path = (
    ROOT / "output" / "unified_adt"
    / (
        "recovery_test_state.json"
        if test_mode
        else "pipeline_state.json"
    )
)

    adt_state = read_json(adt_state_path)

    refs = read_json(REF_FILE)

    if not adt_state.get("completed"):
        raise RuntimeError("ADT pipeline not completed")

    expected_patient = (
        "Patient/" + adt_state["server_patient_id"]
    )

    if refs["patient_reference"] != expected_patient:
        raise RuntimeError("Patient reference mismatch")

    for kind, key in [
        ("Patient", "patient_reference"),
        ("Practitioner", "practitioner_reference"),
        ("Location", "location_reference")
    ]:
        reference = refs[key]

        if not reference.startswith(kind + "/"):
            raise RuntimeError(f"Invalid {kind} reference")

        resource_id = reference.split("/", 1)[1]
        resource = get_resource(kind, resource_id)

        if resource.get("id") != resource_id:
            raise RuntimeError(f"{kind} lookup failed")

        print(f"Firely {kind}: VERIFIED")

    state = load_state(
    adt_state,
    test_mode=test_mode,
    test_run=test_run
    )

    result = build_appointment(
        message=SAMPLE.read_text(encoding="utf-8"),
        patient_reference=refs["patient_reference"],
        practitioner_reference=refs["practitioner_reference"],
        location_reference=refs["location_reference"],
        identifier_system=state["identifier_system"],
        appointment_identifier=(
            state["control_id"] + "-APT20001"
        )
    )

    if (
        result["source_appointment_id"] != "APT20001"
        or result["source_patient_id"] != "P100001"
        or result["source_practitioner_id"] != "D1001"
        or result["source_location_id"] != "MEDSURG-302-A"
    ):
        raise RuntimeError("SIU sample identifiers mismatch")

    appointment = result["appointment"]
    validate_appointment(appointment)

    key = appointment["identifier"][0]["value"]

    print("SIU control ID:", state["control_id"])
    print("Appointment identifier:", key)

    if not execute:
        print("\nDRY RUN: PASS")
        print("No Firely or PostgreSQL writes performed.")
        return

    # A session-level advisory lock serializes cooperating
    # instances of this updated SIU pipeline.
    lock_conn = connect_db()
    lock_key = int.from_bytes(
        sha256(
            (SOURCE + ":" + state["control_id"]).encode()
        ).digest()[:8],
        byteorder="big",
        signed=True
    )

    locked = False
    message_id = None
    processing_started = False

    try:
        with lock_conn.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s)",
                (lock_key,)
            )
            locked = cursor.fetchone()[0]

        lock_conn.commit()

        if not locked:
            raise RuntimeError(
                "Another SIU worker owns this message"
            )

        if state.get("completed"):
            print("SIU pipeline already completed.")
            print("No new uploads requested.")
            return

        message_id, completed = prepare_message(
            state, resume
        )

        if completed:
            saved_id = state.get("server_appointment_id")

            if not saved_id:
                raise RuntimeError(
                    "Completed message requires reconciliation"
                )

            verify_appointment(
                get_resource("Appointment", saved_id),
                state, key, refs
            )
            verify_mapping(message_id, key, saved_id)

            state["completed"] = True
            save_state(state)
            print("Completed SIU state reconciled: PASS")
            return

        processing_started = True

        response = conditional_create(appointment)
        appointment_id = response["resource_id"]

        saved = get_resource(
            "Appointment", appointment_id
        )

        if saved.get("id") != appointment_id:
            raise RuntimeError("Appointment ID mismatch")

        verify_appointment(saved, state, key, refs)

        if crash:
            print("\nSIMULATED SIU PROCESS CRASH")
            print("Appointment reached Firely.")
            print("PostgreSQL mapping NOT saved.")
            print("Original SIU control ID preserved.")
            raise SystemExit(42)

        save_mapping(
            message_id, key, appointment_id
        )

        verify_mapping(
            message_id, key, appointment_id
        )

        update_status(
            message_id,
            "COMPLETED",
            "SIU Appointment synchronized and verified"
        )

        state["server_appointment_id"] = appointment_id
        state["completed"] = True
        save_state(state)

        print(
            "Appointment:",
            "CREATED" if response["created"]
            else "REUSED"
        )

        print("PostgreSQL tracking: COMPLETED")
        print("\nUnified SIU pipeline: PASS")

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
                    "WARNING: Failed to update status:",
                    status_error
                )
        raise

    finally:
        try:
            if locked:
                lock_conn.rollback()
                with lock_conn.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_unlock(%s)",
                        (lock_key,)
                    )
                lock_conn.commit()
        finally:
            lock_conn.close()


if __name__ == "__main__":
    main()
