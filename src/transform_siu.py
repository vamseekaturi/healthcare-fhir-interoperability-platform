
from pathlib import Path
from datetime import datetime, timedelta
from html import escape
import json

ROOT = Path(__file__).resolve().parent.parent
INPUT = ROOT / "hl7" / "samples" / "siu_s12.hl7"
OUTPUT = ROOT / "output"


def get_field(fields, number):
    return fields[number] if len(fields) > number else ""


def load_resource(filename):
    return json.loads(
        (OUTPUT / filename).read_text(encoding="utf-8")
    )


def main():
    message = INPUT.read_text(encoding="utf-8")

    segments = {}

    for line in message.splitlines():
        if not line.strip():
            continue

        fields = line.strip().split("|")
        segments.setdefault(fields[0], []).append(fields)

    msh = segments["MSH"][0]
    sch = segments["SCH"][0]
    pid = segments["PID"][0]
    ais = segments["AIS"][0]

    if get_field(msh, 8) != "SIU^S12":
        raise ValueError("Expected SIU^S12 message")

    appointment_id = get_field(sch, 1)
    patient_id = get_field(pid, 3).split("^")[0]

    service_parts = get_field(ais, 3).split("^")
    service_code = service_parts[0]
    service_name = (
        service_parts[1]
        if len(service_parts) > 1
        else service_code
    )

    start_raw = get_field(ais, 4)
    duration_raw = get_field(ais, 7)

    if not appointment_id or not patient_id:
        raise ValueError("Missing appointment or patient ID")

    start_time = datetime.strptime(
        start_raw, "%Y%m%d%H%M%S%z"
    )

    duration = int(duration_raw)

    if duration <= 0:
        raise ValueError("Duration must be positive")

    end_time = start_time + timedelta(minutes=duration)

    patient = load_resource("patient.json")
    practitioner = load_resource("practitioner.json")
    location = load_resource("location.json")

    local_patient_id = patient["identifier"][0]["value"]

    if patient_id != local_patient_id:
        raise ValueError("Patient ID does not match")

    aip = segments["AIP"][0]
    ail = segments["AIL"][0]

    doctor_id = get_field(aip, 3).split("^")[0]
    location_parts = get_field(ail, 3).split("^")

    expected_location_id = (
        "loc-" + "-".join(location_parts[:3])
    )

    if doctor_id != practitioner["identifier"][0]["value"]:
        raise ValueError("Practitioner ID mismatch")

    if expected_location_id != location["id"]:
        raise ValueError("Location ID mismatch")

    appointment = {
        "resourceType": "Appointment",
        "id": f"appt-{appointment_id}",
        "identifier": [{
            "value": appointment_id
        }],
        "status": "booked",
        "serviceType": [{
            "text": service_name
        }],
        "start": start_time.isoformat(timespec="seconds"),
        "end": end_time.isoformat(timespec="seconds"),
        "minutesDuration": duration,
        "participant": [
            {
                "actor": {
                    "reference": f"Patient/{patient['id']}"
                },
                "status": "accepted"
            },
            {
                "actor": {
                    "reference": (
                        f"Practitioner/{practitioner['id']}"
                    )
                },
                "status": "accepted"
            },
            {
                "actor": {
                    "reference": f"Location/{location['id']}"
                },
                "status": "accepted"
            }
        ],
        "text": {
            "status": "generated",
            "div": (
                '<div xmlns="http://www.w3.org/1999/xhtml">'
                f'<p>Appointment: {escape(service_name)}</p>'
                f'<p>Appointment ID: {escape(appointment_id)}</p>'
                '</div>'
            )
        }
    }

    output_file = OUTPUT / "appointment.json"

    output_file.write_text(
        json.dumps(appointment, indent=4),
        encoding="utf-8"
    )

    print("FHIR Appointment generated successfully!")
    print("Appointment ID:", appointment_id)
    print("Start:", appointment["start"])
    print("End:", appointment["end"])
    print("Participants:", len(appointment["participant"]))
    print("Saved to:", output_file)


if __name__ == "__main__":
    main()
