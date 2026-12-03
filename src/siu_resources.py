
from pathlib import Path
from datetime import datetime, timedelta
from html import escape
import json
import subprocess


ROOT = Path(__file__).resolve().parent.parent

SAMPLE = ROOT / "hl7" / "samples" / "siu_s12.hl7"
OUTPUT = ROOT / "output" / "unified_siu"
VALIDATOR = ROOT / "tools" / "validator_cli.jar"


def get_field(fields, number):
    return fields[number] if len(fields) > number else ""


def parse_siu(message):
    segments = {}

    for line in message.splitlines():
        if not line.strip():
            continue

        fields = line.strip().split("|")
        segments.setdefault(fields[0], []).append(fields)

    required = [
        "MSH", "SCH", "PID",
        "AIS", "AIP", "AIL"
    ]

    for segment in required:
        if len(segments.get(segment, [])) != 1:
            raise ValueError(
                f"Expected one {segment} segment"
            )

    if get_field(segments["MSH"][0], 8) != "SIU^S12":
        raise ValueError("Expected SIU^S12 message")

    return segments


def build_appointment(
    message,
    patient_reference,
    practitioner_reference,
    location_reference,
    identifier_system,
    appointment_identifier
):
    segments = parse_siu(message)

    msh = segments["MSH"][0]
    sch = segments["SCH"][0]
    pid = segments["PID"][0]
    ais = segments["AIS"][0]
    aip = segments["AIP"][0]
    ail = segments["AIL"][0]

    control_id = get_field(msh, 9)
    source_appointment_id = get_field(sch, 1)
    source_patient_id = get_field(
        pid, 3
    ).split("^")[0]
    source_practitioner_id = get_field(
        aip, 3
    ).split("^")[0]

    location_parts = get_field(
        ail, 3
    ).split("^")

    source_location_id = "-".join(location_parts[:3])

    if not all([
        control_id,
        source_appointment_id,
        source_patient_id,
        source_practitioner_id,
        source_location_id
    ]):
        raise ValueError("Missing required SIU identifiers")

    service_parts = get_field(ais, 3).split("^")

    service_name = (
        service_parts[1]
        if len(service_parts) > 1
        else service_parts[0]
    )

    start = datetime.strptime(
        get_field(ais, 4),
        "%Y%m%d%H%M%S%z"
    )

    duration = int(get_field(ais, 7))

    if duration <= 0:
        raise ValueError("Invalid appointment duration")

    end = start + timedelta(minutes=duration)

    references = [
        ("Patient", patient_reference),
        ("Practitioner", practitioner_reference),
        ("Location", location_reference)
    ]

    for kind, reference in references:
        if not reference.startswith(f"{kind}/"):
            raise ValueError(
                f"Invalid {kind} reference"
            )

    if not identifier_system or not appointment_identifier:
        raise ValueError(
            "Stable Appointment identifier required"
        )

    appointment = {
        "resourceType": "Appointment",
        "identifier": [{
            "system": identifier_system,
            "value": appointment_identifier
        }],
        "status": "booked",
        "serviceType": [{
            "text": service_name
        }],
        "start": start.isoformat(timespec="seconds"),
        "end": end.isoformat(timespec="seconds"),
        "minutesDuration": duration,
        "participant": [
            {
                "actor": {"reference": reference},
                "status": "accepted"
            }
            for _, reference in references
        ],
        "text": {
            "status": "generated",
            "div": (
                '<div xmlns="http://www.w3.org/1999/xhtml">'
                f'<p>Appointment: {escape(service_name)}</p>'
                f'<p>Source ID: '
                f'{escape(source_appointment_id)}</p>'
                '</div>'
            )
        }
    }

    return {
        "appointment": appointment,
        "control_id": control_id,
        "source_appointment_id": source_appointment_id,
        "source_patient_id": source_patient_id,
        "source_practitioner_id": source_practitioner_id,
        "source_location_id": source_location_id
    }


def validate_appointment(resource):
    OUTPUT.mkdir(parents=True, exist_ok=True)

    path = OUTPUT / "appointment_draft.json"

    path.write_text(
        json.dumps(resource, indent=4),
        encoding="utf-8"
    )

    result = subprocess.run(
        [
            "java",
            "-jar",
            str(VALIDATOR),
            str(path),
            "-version",
            "4.0.1"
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
            "Appointment validation failed:\n"
            + report[-3000:]
        )

    print("Appointment FHIR R4 validation: PASS")


def main():
    print("Starting reusable SIU transformation test...\n")

    message = SAMPLE.read_text(encoding="utf-8")

    result = build_appointment(
        message=message,
        patient_reference="Patient/synthetic-patient",
        practitioner_reference="Practitioner/synthetic-doctor",
        location_reference="Location/synthetic-location",
        identifier_system="urn:uuid:0f0c5a9e-84af-4e9d-a69b-6b91019f16a2",
        appointment_identifier="SIU-LOCAL-TEST-APT20001"
    )

    appointment = result["appointment"]

    print("HL7 message type: SIU^S12")
    print("Control ID:", result["control_id"])
    print(
        "Source Appointment ID:",
        result["source_appointment_id"]
    )
    print("Appointment start:", appointment["start"])
    print("Appointment end:", appointment["end"])
    print(
        "Appointment duration:",
        appointment["minutesDuration"], "minutes"
    )
    print(
        "FHIR participants:",
        len(appointment["participant"])
    )

    if result["source_patient_id"] != "P100001":
        raise RuntimeError("Unexpected Patient fixture")

    if result["source_practitioner_id"] != "D1001":
        raise RuntimeError("Unexpected Practitioner fixture")

    if result["source_location_id"] != "MEDSURG-302-A":
        raise RuntimeError("Unexpected Location fixture")

    if appointment["minutesDuration"] != 30:
        raise RuntimeError("Incorrect duration")

    if len(appointment["participant"]) != 3:
        raise RuntimeError("Incorrect participants")

    print("Source identifiers: PASS")
    print("Appointment participants: PASS")

    validate_appointment(appointment)

    print("\nReusable SIU transformation test: PASS")
    print("No PostgreSQL or Firely writes performed.")


if __name__ == "__main__":
    main()
