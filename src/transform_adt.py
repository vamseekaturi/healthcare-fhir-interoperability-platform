from html import escape
from pathlib import Path
from datetime import datetime
import json


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def read_hl7(file_path):
    return Path(file_path).read_text(encoding="utf-8")


def parse_hl7(message):
    segments = {}

    for line in message.splitlines():
        line = line.strip()

        if not line:
            continue

        fields = line.split("|")
        segment_name = fields[0]

        segments.setdefault(segment_name, []).append(fields)

    return segments


def get_field(fields, number):
    return fields[number] if len(fields) > number else ""


def convert_patient(segments):
    if "PID" not in segments:
        raise ValueError("PID segment not found")

    pid = segments["PID"][0]

    patient_id = get_field(pid, 3).split("^")[0]
    name = get_field(pid, 5).split("^")
    birth_date = get_field(pid, 7)
    gender = get_field(pid, 8)
    address = get_field(pid, 11).split("^")

    gender_mapping = {
        "M": "male",
        "F": "female",
        "O": "other",
        "U": "unknown"
    }

    patient = {
        "resourceType": "Patient",
        "identifier": [
    {
        "value": patient_id
    }
],
        "name": [
            {
                "family": name[0],
                "given": name[1:] if len(name) > 1 else []
            }
        ],
        "gender": gender_mapping.get(gender, "unknown")
    }

    if birth_date:
        patient["birthDate"] = datetime.strptime(
            birth_date, "%Y%m%d"
        ).strftime("%Y-%m-%d")

    if len(address) >= 6:
        patient["address"] = [
            {
                "line": [address[0]],
                "city": address[2],
                "state": address[3],
                "postalCode": address[4],
                "country": address[5]
            }
        ]

    display_name = " ".join(
        part for part in [
            *patient["name"][0]["given"],
            patient["name"][0]["family"]
        ] if part
    )

    patient["text"] = {
        "status": "generated",
        "div": (
            '<div xmlns="http://www.w3.org/1999/xhtml">'
            f'<p>Patient: {escape(display_name)}</p>'
            f'<p>MRN: {escape(patient_id)}</p>'
            '</div>'
        )
    }

    return patient


def convert_encounter(segments, patient):
    if "PV1" not in segments:
        raise ValueError("PV1 segment not found")

    pv1 = segments["PV1"][0]

    patient_class = get_field(pv1, 2)
    location = get_field(pv1, 3).split("^")
    doctor = get_field(pv1, 7).split("^")

    class_mapping = {
        "I": ("IMP", "inpatient encounter"),
        "O": ("AMB", "ambulatory"),
        "E": ("EMER", "emergency")
    }

    if patient_class not in class_mapping:
        raise ValueError(
            f"Unsupported patient class: {patient_class}"
        )

    class_code, class_display = class_mapping[patient_class]

    encounter = {
        "resourceType": "Encounter",
        "status": "in-progress",
        "class": {
            "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
            "code": class_code,
            "display": class_display
        },
        "subject": {
            "reference": f"Patient/{patient['id']}"
        }
    }

    if get_field(pv1, 3):
        encounter["location"] = [
            {
                "location": {
                    "display": " / ".join(
                        part for part in location[:3] if part
                    )
                }
            }
        ]

    if get_field(pv1, 7):
        doctor_name = " ".join(
            part for part in doctor[1:3] if part
        )

        encounter["participant"] = [
            {
                "individual": {
                    "display": (
                        f"{doctor_name} ({doctor[0]})"
                    )
                }
            }
        ]


    patient_id = patient["id"]

    location_display = " / ".join(
        part for part in location[:3] if part
    )

    encounter["text"] = {
        "status": "generated",
        "div": (
            '<div xmlns="http://www.w3.org/1999/xhtml">'
            '<p>Hospital Encounter</p>'
            f'<p>Patient ID: {escape(patient_id)}</p>'
            f'<p>Encounter Class: {escape(class_display)}</p>'
            f'<p>Location: {escape(location_display)}</p>'
            '</div>'
        )
    }

    return encounter



def main():
    input_path = (
        PROJECT_ROOT / "hl7" / "samples" / "adt_a01.hl7"
    )

    output_dir = PROJECT_ROOT / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    message = read_hl7(input_path)
    segments = parse_hl7(message)

    patient = convert_patient(segments)
    patient["id"] = patient["identifier"][0]["value"]

    encounter = convert_encounter(segments, patient)

    practitioner = convert_practitioner(segments)
    location = convert_location(segments)

    encounter["participant"] = [{
        "individual": {
            "reference": f"Practitioner/{practitioner['id']}"
        }
    }]

    encounter["location"] = [{
        "location": {
            "reference": f"Location/{location['id']}"
        }
    }]

    for filename, resource in [
        ("practitioner.json", practitioner),
        ("location.json", location),
        ("encounter.json", encounter)
    ]:
        (output_dir / filename).write_text(
            json.dumps(resource, indent=4),
            encoding="utf-8"
        )

    patient_path = output_dir / "patient.json"
    encounter_path = output_dir / "encounter.json"

    patient_path.write_text(
        json.dumps(patient, indent=4),
        encoding="utf-8"
    )

    encounter_path.write_text(
        json.dumps(encounter, indent=4),
        encoding="utf-8"
    )

    print("FHIR Patient generated successfully!")
    print("FHIR Encounter generated successfully!")

    print(f"Patient saved to: {patient_path}")
    print(f"Encounter saved to: {encounter_path}")


def convert_practitioner(segments):
    pv1 = segments["PV1"][0]
    doctor = get_field(pv1, 7).split("^")

    doctor_id = doctor[0]
    family = doctor[1] if len(doctor) > 1 else ""
    given = doctor[2] if len(doctor) > 2 else ""

    if not doctor_id:
        raise ValueError("Attending doctor ID is missing")

    practitioner = {
        "resourceType": "Practitioner",
        "id": f"prac-{doctor_id}",
        "identifier": [{"value": doctor_id}],
        "name": [{
            "family": family,
            "given": [given] if given else []
        }],
        "text": {
            "status": "generated",
            "div": (
                '<div xmlns="http://www.w3.org/1999/xhtml">'
                f'<p>Practitioner: {escape(given)} '
                f'{escape(family)}</p>'
                '</div>'
            )
        }
    }

    return practitioner


def convert_location(segments):
    pv1 = segments["PV1"][0]
    parts = get_field(pv1, 3).split("^")

    ward = parts[0] if len(parts) > 0 else ""
    room = parts[1] if len(parts) > 1 else ""
    bed = parts[2] if len(parts) > 2 else ""

    if not ward:
        raise ValueError("Hospital ward is missing")

    location_id = f"loc-{ward}-{room}-{bed}"
    location_name = f"{ward} Room {room} Bed {bed}"

    location = {
        "resourceType": "Location",
        "id": location_id,
        "status": "active",
        "mode": "instance",
        "name": location_name.strip(),
        "text": {
            "status": "generated",
            "div": (
                '<div xmlns="http://www.w3.org/1999/xhtml">'
                f'<p>{escape(location_name)}</p>'
                '</div>'
            )
        }
    }

    return location


if __name__ == "__main__":
    main()
