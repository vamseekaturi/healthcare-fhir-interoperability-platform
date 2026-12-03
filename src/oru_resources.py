
from datetime import datetime
from pathlib import Path
from html import escape
import json


ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "hl7" / "samples" / "oru_r01.hl7"


def field(fields, number):
    return fields[number] if len(fields) > number else ""


def parse_oru(message):
    segments = [
        line.strip().split("|")
        for line in message.splitlines()
        if line.strip()
    ]

    if not segments or segments[0][0] != "MSH":
        raise ValueError("HL7 MSH segment missing")

    if field(segments[0], 8) != "ORU^R01":
        raise ValueError("Expected ORU^R01 message")

    patients = [
        fields for fields in segments
        if fields[0] == "PID"
    ]

    if len(patients) != 1:
        raise ValueError("Expected exactly one PID")

    patient_id = field(patients[0], 3).split("^")[0]

    if not patient_id:
        raise ValueError("Patient identifier missing")

    return segments, patient_id


def build_oru_resources(
    message,
    patient_reference,
    identifier_system,
    control_id
):
    segments, source_patient_id = parse_oru(message)

    if not patient_reference.startswith("Patient/"):
        raise ValueError("Valid Patient reference required")

    if not identifier_system or not control_id:
        raise ValueError("Stable identifiers required")

    observations = []

    for fields in segments:
        if fields[0] != "OBX":
            continue

        if field(fields, 2) != "NM":
            raise ValueError("Only numeric OBX supported")

        code_parts = field(fields, 3).split("^")
        code = code_parts[0]

        if not code:
            raise ValueError("OBX observation code missing")

        name = (
            code_parts[1]
            if len(code_parts) > 1
            else code
        )

        raw_time = field(fields, 14)
        observer = field(fields, 16)

        if not raw_time or not observer:
            raise ValueError(
                "OBX observation time or observer missing"
            )

        if field(fields, 11) != "F":
            raise ValueError("Expected final OBX status")

        effective_time = datetime.strptime(
            raw_time, "%Y%m%d%H%M%S%z"
        ).isoformat(timespec="seconds")

        value = float(field(fields, 5))
        unit = field(fields, 6)

        index = len(observations) + 1
        observation_key = f"{control_id}-OBX-{index}"

        observer_parts = observer.split("^")
        observer_id = observer_parts[0]
        observer_name = " ".join(
            part for part in (
                observer_parts[2:3]
                + observer_parts[1:2]
            )
            if part
        )

        observation = {
            "resourceType": "Observation",
            "identifier": [{
                "system": identifier_system,
                "value": observation_key
            }],
            "status": "final",
            "category": [{
                "coding": [{
                    "system": (
                        "http://terminology.hl7.org/"
                        "CodeSystem/observation-category"
                    ),
                    "code": "laboratory"
                }]
            }],
            "code": {
                "coding": [{
                    "system": "http://loinc.org",
                    "code": code
                }],
                "text": name
            },
            "subject": {
                "reference": patient_reference
            },
            "effectiveDateTime": effective_time,
            "performer": [{
                "identifier": {
                    "value": observer_id
                },
                "display": observer_name
            }],
            "valueQuantity": {
                "value": value,
                "unit": unit,
                "system": "http://unitsofmeasure.org",
                "code": unit
            },
            "text": {
                "status": "generated",
                "div": (
                    '<div xmlns="http://www.w3.org/1999/xhtml">'
                    f'<p>{escape(name)}: {value} '
                    f'{escape(unit)}</p></div>'
                )
            }
        }

        observations.append(observation)

    if not observations:
        raise ValueError("No OBX segments found")

    timestamps = {
        item["effectiveDateTime"]
        for item in observations
    }

    if len(timestamps) != 1:
        raise ValueError(
            "Observations have different timestamps"
        )

    report = {
        "resourceType": "DiagnosticReport",
        "identifier": [{
            "system": identifier_system,
            "value": f"{control_id}-REPORT"
        }],
        "status": "final",
        "category": [{
            "coding": [{
                "system": (
                    "http://terminology.hl7.org/"
                    "CodeSystem/v2-0074"
                ),
                "code": "LAB"
            }]
        }],
        "code": {
            "coding": [{
                "system": "http://loinc.org",
                "code": "58410-2"
            }],
            "text": "Complete blood count"
        },
        "subject": {
            "reference": patient_reference
        },
        "effectiveDateTime": timestamps.pop(),
        #"result": [],
        "text": {
            "status": "generated",
            "div": (
                '<div xmlns="http://www.w3.org/1999/xhtml">'
                '<p>Laboratory diagnostic report</p>'
                '</div>'
            )
        }
    }

    return {
        "source_patient_id": source_patient_id,
        "observations": observations,
        "diagnostic_report": report
    }


def main():
    message = SAMPLE.read_text(encoding="utf-8")

    result = build_oru_resources(
        message=message,
        patient_reference="Patient/SYNTHETIC-TEST",
        identifier_system="urn:uuid:oru-local-test",
        control_id="ORU-LOCAL-TEST"
    )

    print("Starting reusable ORU transformation test...\n")

    print(
        "HL7 Patient identifier:",
        result["source_patient_id"]
    )

    print(
        "FHIR Observations generated:",
        len(result["observations"])
    )

    print(
        "FHIR DiagnosticReport generated:",
        result["diagnostic_report"]["resourceType"]
    )

    assert all(
        obs["subject"]["reference"]
        == "Patient/SYNTHETIC-TEST"
        for obs in result["observations"]
    )

    print("FHIR Patient references: PASS")

    identifiers = [
        obs["identifier"][0]["value"]
        for obs in result["observations"]
    ]

    assert len(identifiers) == len(set(identifiers))

    print("Stable Observation identifiers: PASS")

    assert (
        result["diagnostic_report"]
        ["identifier"][0]["value"]
        == "ORU-LOCAL-TEST-REPORT"
    )

    print("Stable DiagnosticReport identifier: PASS")

    print("\nReusable ORU transformation test: PASS")
    print("No PostgreSQL or Firely writes performed.")


if __name__ == "__main__":
    main()
