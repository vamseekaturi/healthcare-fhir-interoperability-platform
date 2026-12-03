
from pathlib import Path
from hashlib import sha256
import json
import os
import sys

from oru_resources import build_oru_resources, SAMPLE
from unified_oru_pipeline import (
    load_patient_state,
    verify_patient,
    validate_resource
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
OUTPUT = ROOT / "output" / "unified_oru"
STATE_FILE = OUTPUT / "sync_state.json"
SOURCE = "UNIFIED_ORU_SYNTHETIC_PIPELINE"


def save_state(state):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    temporary = STATE_FILE.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(state, indent=4),
        encoding="utf-8"
    )

    os.replace(temporary, STATE_FILE)


def load_state(adt_state, test_mode=False):
    suffix = "-ORU-RECOVERY" if test_mode else "-ORU"
    expected_control_id = adt_state["control_id"] + suffix
    if STATE_FILE.exists():
        state = json.loads(
            STATE_FILE.read_text(encoding="utf-8")
        )
    else:
        state = {
            "control_id": expected_control_id,
            "identifier_system": adt_state["identifier_system"],
            "patient_id": adt_state["server_patient_id"],
            "completed": False
        }

        save_state(state)

    if state["patient_id"] != adt_state["server_patient_id"]:
        raise RuntimeError("ORU Patient identity mismatch")

    if (
        state["identifier_system"]
        != adt_state["identifier_system"]
    ):
        raise RuntimeError("Identifier system mismatch")

    if state["control_id"] != expected_control_id:
        raise RuntimeError("ORU control ID mismatch")

    return state


def reference_matches(actual, kind, resource_id):
    relative = f"{kind}/{resource_id}"

    return actual in (
        relative,
        f"{FHIR_BASE_URL.rstrip('/')}/{relative}"
    )


def identifier_matches(resource, system, value):
    return any(
        item.get("system") == system
        and item.get("value") == value
        for item in resource.get("identifier", [])
    )


def verify_resource(resource, expected, state, kind, key):
    if resource.get("resourceType") != kind:
        raise RuntimeError(f"{kind} resource type mismatch")

    if not identifier_matches(
        resource,
        state["identifier_system"],
        key
    ):
        raise RuntimeError(
            f"{kind} stable identifier mismatch"
        )

    if not reference_matches(
        resource.get("subject", {}).get("reference"),
        "Patient",
        state["patient_id"]
    ):
        raise RuntimeError(
            f"{kind} Patient reference mismatch"
        )

    if resource.get("id") != expected:
        raise RuntimeError(f"{kind} server ID mismatch")


def save_mapping_safe(message_id, kind, resource_id, key):
    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT fhir_resource_id, source_identifier
                FROM fhir_resource_mappings
                WHERE message_id = %s
                  AND resource_type = %s
                  AND (
                      source_identifier = %s
                      OR fhir_resource_id = %s
                  )
                FOR UPDATE
            """, (message_id, kind, key, resource_id))

            rows = cursor.fetchall()

            if rows:
                if (
                    len(rows) != 1
                    or rows[0][0] != resource_id
                    or rows[0][1] != key
                ):
                    raise RuntimeError(
                        f"Conflicting mapping for {key}"
                    )

                print(f"{kind} {key}: MAPPING REUSED")
                return

            record_mapping(
                cursor,
                message_id,
                kind,
                resource_id,
                source_identifier=key
            )

            print(f"{kind} {key}: MAPPED")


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
        raise RuntimeError("Duplicate tracking records")

    return rows[0] if rows else None


def start_or_resume(state, resume):
    existing = lookup_message(state["control_id"])

    if existing is None:
        if resume:
            raise RuntimeError(
                "Cannot resume: message not registered"
            )

        message_id = register_message(
            state["control_id"],
            "ORU^R01",
            SOURCE
        )

        state["message_id"] = message_id
        save_state(state)

        update_status(message_id, "PROCESSING")

        print("New ORU message:", message_id)
        return message_id, False

    message_id, status = existing

    if (
        state.get("message_id") is not None
        and state["message_id"] != message_id
    ):
        raise RuntimeError(
            "Local and PostgreSQL message IDs conflict"
        )

    state["message_id"] = message_id
    save_state(state)

    if status == "COMPLETED":
        print("Existing message status: COMPLETED")
        return message_id, True

    if not resume:
        raise RuntimeError(
            f"Existing message status: {status}. "
            "Inspect the previous run, then use --resume."
        )

    if status == "FAILED":
        with connect_db() as conn:
            with conn.cursor() as cursor:
                claim_retry(cursor, message_id)

        print("FAILED message claimed for retry")
        return message_id, False

    if status == "RECEIVED":
        update_status(message_id, "PROCESSING")
        print("RECEIVED message resumed")
        return message_id, False

    if status == "PROCESSING":
        with connect_db() as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT processing_status
                    FROM hl7_messages
                    WHERE message_id = %s
                    FOR UPDATE NOWAIT
                """, (message_id,))

                row = cursor.fetchone()

                if row is None or row[0] != "PROCESSING":
                    raise RuntimeError(
                        "Message state changed during resume"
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
                        'ORU_RECOVERY_RESUMED',
                        'PROCESSING',
                        'Operator-approved ORU recovery'
                    )
                """, (message_id,))

        print("Interrupted ORU message resumed")
        return message_id, False

    raise RuntimeError(f"Unsupported status: {status}")


def verify_all(message_id, state, expected):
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

    actual = {
        (kind, key): resource_id
        for kind, key, resource_id in rows
    }

    if len(rows) != 3 or actual != expected:
        raise RuntimeError(
            "ORU PostgreSQL mapping verification failed"
        )

    print("PostgreSQL ORU mappings: PASS")


def lock_pipeline(conn, control_id):
    key = int.from_bytes(
        sha256(
            (SOURCE + ":" + control_id).encode()
        ).digest()[:8],
        byteorder="big",
        signed=True
    )

    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_lock(%s)",
            (key,)
        )

        if not cursor.fetchone()[0]:
            raise RuntimeError(
                "Another ORU pipeline worker is active"
            )

    conn.commit()
    return key


def main():
    global STATE_FILE

    args = set(sys.argv[1:])

    allowed = {
        "--execute",
        "--resume",
        "--recovery-test",
        "--simulate-crash-after-observation"
    }

    if args - allowed:
        raise ValueError("Unknown command-line option")

    execute = "--execute" in args
    resume = "--resume" in args
    test_mode = "--recovery-test" in args
    crash = "--simulate-crash-after-observation" in args

    if resume and not execute:
        raise ValueError("--resume requires --execute")

    if crash and not (execute and test_mode):
        raise ValueError(
            "Crash simulation requires "
            "--execute --recovery-test"
        )

    if crash and resume:
        raise ValueError(
            "Cannot simulate a crash during recovery"
        )

    if test_mode:
        STATE_FILE = OUTPUT / "recovery_test_state.json"

    if resume and not execute:
        raise ValueError("--resume requires --execute")

    print("Starting unified ORU synchronization...\n")

    adt_state = load_patient_state()
    patient_id = verify_patient(adt_state)
    state = load_state(adt_state, test_mode=test_mode)

    result = build_oru_resources(
        message=SAMPLE.read_text(encoding="utf-8"),
        patient_reference=f"Patient/{patient_id}",
        identifier_system=state["identifier_system"],
        control_id=state["control_id"]
    )

    if result["source_patient_id"] != "P100001":
        raise RuntimeError(
            "Unexpected synthetic ORU Patient ID"
        )

    observations = result["observations"]
    report = result["diagnostic_report"]

    if len(observations) != 2:
        raise RuntimeError(
            "Expected two synthetic Observations"
        )

    for index, obs in enumerate(observations, 1):
        validate_resource(
            obs,
            f"sync_observation_{index}.json"
        )

    validate_resource(
        report,
        "sync_diagnostic_report_draft.json"
    )

    print("ORU control ID:", state["control_id"])
    print("Observations:", len(observations))
    print("DiagnosticReport: READY")
    print("FHIR validation: PASS")

    if not execute:
        print("\nDRY RUN: PASS")
        print("No PostgreSQL or Firely writes performed.")
        return

    if state.get("completed"):
        print("ORU pipeline already completed.")
        print("No new uploads requested.")
        return

    lock_conn = connect_db()
    lock_key = None
    message_id = None
    processing_started = False

    try:
        lock_key = lock_pipeline(
            lock_conn, state["control_id"]
        )

        message_id, completed = start_or_resume(
            state, resume
        )

        if completed:
            raise RuntimeError(
                "PostgreSQL is already COMPLETED. "
                "Verify existing mappings before "
                "updating local state."
            )

        processing_started = True
        expected = {}
        observation_ids = []

        for index, obs in enumerate(observations, 1):
            key = obs["identifier"][0]["value"]

            sync_result = conditional_create(obs)
            resource_id = sync_result["resource_id"]

            saved = get_resource(
                "Observation", resource_id
            )

            verify_resource(
                saved, resource_id, state,
                "Observation", key
            )

            if crash and index == 1:
                print("\nSIMULATED ORU PROCESS CRASH")
                print("Observation 1 reached Firely.")
                print("PostgreSQL mapping NOT saved.")
                print("Original ORU control ID preserved.")
                raise SystemExit(42)

            save_mapping_safe(
                message_id,
                "Observation",
                resource_id,
                key
            )

            expected[("Observation", key)] = resource_id
            observation_ids.append(resource_id)

            action = (
                "CREATED" if sync_result["created"]
                else "REUSED"
            )
            print(f"Observation {index}: {action}")

        report["result"] = [
            {"reference": f"Observation/{resource_id}"}
            for resource_id in observation_ids
        ]

        validate_resource(
            report,
            "sync_diagnostic_report_final.json"
        )

        report_key = report["identifier"][0]["value"]
        report_result = conditional_create(report)
        report_id = report_result["resource_id"]

        saved_report = get_resource(
            "DiagnosticReport", report_id
        )

        verify_resource(
            saved_report,
            report_id,
            state,
            "DiagnosticReport",
            report_key
        )

        actual_refs = [
            item.get("reference")
            for item in saved_report.get("result", [])
        ]

        if len(actual_refs) != len(observation_ids):
            raise RuntimeError(
                "DiagnosticReport result count mismatch"
            )

        for resource_id in observation_ids:
            if not any(
                reference_matches(
                    ref, "Observation", resource_id
                )
                for ref in actual_refs
            ):
                raise RuntimeError(
                    "DiagnosticReport Observation link missing"
                )

        print("DiagnosticReport references: PASS")

        save_mapping_safe(
            message_id,
            "DiagnosticReport",
            report_id,
            report_key
        )

        expected[
            ("DiagnosticReport", report_key)
        ] = report_id

        verify_all(message_id, state, expected)

        update_status(
            message_id,
            "COMPLETED",
            "ORU Observations and report verified"
        )

        state["completed"] = True
        state["observation_ids"] = observation_ids
        state["diagnostic_report_id"] = report_id
        save_state(state)

        print("\nORU processing: COMPLETED")
        print("Unified ORU synchronization: PASS")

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
                    "WARNING: Could not mark FAILED:",
                    status_error
                )
        raise

    finally:
        if lock_key is not None:
            try:
                lock_conn.rollback()
                with lock_conn.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_unlock(%s)",
                        (lock_key,)
                    )
                lock_conn.commit()
            finally:
                lock_conn.close()
        else:
            lock_conn.close()


if __name__ == "__main__":
    main()
