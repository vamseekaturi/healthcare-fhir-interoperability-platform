
from pathlib import Path
import json
import os
import psycopg

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output"
SAMPLES = ROOT / "hl7" / "samples"

FHIR_URL = "https://server.fire.ly/r4"

PATIENT_ID = "3812a2a7-1c7b-4668-9801-7c26b6f8f463"
ENCOUNTER_ID = "5fb18c24-141a-4997-9c7d-889dd218abd8"


def read_json(filename):
    return json.loads(
        (OUTPUT / filename).read_text(encoding="utf-8")
    )


def read_message_header(filename):
    message = (SAMPLES / filename).read_text(
        encoding="utf-8"
    )

    for line in message.splitlines():
        if line.startswith("MSH|"):
            fields = line.split("|")

            return {
                "source": fields[2] + "/" + fields[3],
                "type": fields[8],
                "control_id": fields[9]
            }

    raise ValueError(f"MSH segment missing: {filename}")


def register_message(cursor, filename):
    header = read_message_header(filename)

    cursor.execute("""
        INSERT INTO hl7_messages (
            hl7_control_id,
            message_type,
            source_system,
            processing_status,
            processed_at
        )
        VALUES (%s, %s, %s, 'COMPLETED', NOW())
        ON CONFLICT (source_system, hl7_control_id)
        DO UPDATE SET
            processing_status = 'COMPLETED',
            processed_at = COALESCE(
                hl7_messages.processed_at,
                EXCLUDED.processed_at
            )
        RETURNING message_id
    """, (
        header["control_id"],
        header["type"],
        header["source"]
    ))

    message_id = cursor.fetchone()[0]

    cursor.execute("""
        INSERT INTO pipeline_audit_logs (
            message_id,
            event_type,
            event_status,
            details
        )
        SELECT %s, 'HISTORICAL_IMPORT',
               'SUCCESS', 'Previous FHIR sync registered'
        WHERE NOT EXISTS (
            SELECT 1
            FROM pipeline_audit_logs
            WHERE message_id = %s
              AND event_type = 'HISTORICAL_IMPORT'
        )
    """, (message_id, message_id))

    print(
        f"Registered {header['type']} "
        f"({header['control_id']}): message_id={message_id}"
    )

    return message_id


def register_mapping(cursor, message_id, resource_type,
                     resource_id, source_identifier=None):
    if not resource_id:
        raise ValueError("Missing FHIR resource ID")

    cursor.execute("""
        INSERT INTO fhir_resource_mappings (
            message_id,
            resource_type,
            source_identifier,
            fhir_resource_id,
            fhir_server_url
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (
            message_id, resource_type, fhir_resource_id
        )
        DO NOTHING
    """, (
        message_id,
        resource_type,
        source_identifier,
        resource_id,
        FHIR_URL
    ))


def main():
    care = read_json("firely_sync.json")
    lab = read_json("firely_lab_sync.json")
    appointment = read_json(
        "firely_appointment_sync.json"
    )

    password = os.environ.get("PGPASSWORD")

    if not password:
        raise RuntimeError(
            "PGPASSWORD environment variable not set"
        )

    with psycopg.connect(
        host="localhost",
        port=5432,
        dbname="healthcare_interop",
        user="healthcare_app",
        password=password
    ) as conn:

        with conn.cursor() as cursor:
            adt_id = register_message(
                cursor, "adt_a01.hl7"
            )

            for resource_type, resource_id in [
                ("Patient", PATIENT_ID),
                ("Encounter", ENCOUNTER_ID),
                ("Practitioner", care["Practitioner"]),
                ("Location", care["Location"])
            ]:
                register_mapping(
                    cursor, adt_id,
                    resource_type, resource_id
                )

            oru_id = register_message(
                cursor, "oru_r01.hl7"
            )

            for resource_type, resource_id in [
                ("Observation", lab["observation_1"]),
                ("Observation", lab["observation_2"]),
                ("DiagnosticReport", lab["diagnostic_report"])
            ]:
                register_mapping(
                    cursor, oru_id,
                    resource_type, resource_id
                )

            siu_id = register_message(
                cursor, "siu_s12.hl7"
            )

            register_mapping(
                cursor,
                siu_id,
                "Appointment",
                appointment["appointment_id"]
            )

            cursor.execute(
                "SELECT COUNT(*) FROM hl7_messages"
            )
            print(
                "\nTotal messages:",
                cursor.fetchone()[0]
            )

            cursor.execute(
                "SELECT COUNT(*) FROM fhir_resource_mappings"
            )
            print(
                "Total FHIR mappings:",
                cursor.fetchone()[0]
            )

            cursor.execute(
                "SELECT COUNT(*) FROM pipeline_audit_logs"
            )
            print(
                "Total audit events:",
                cursor.fetchone()[0]
            )

    print("\nHistorical registration completed!")


if __name__ == "__main__":
    main()
