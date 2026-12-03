
from pathlib import Path
from html import escape
import json

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output"


def load_json(filename):
    return json.loads(
        (OUTPUT / filename).read_text(encoding="utf-8")
    )


def save_json(filename, resource):
    (OUTPUT / filename).write_text(
        json.dumps(resource, indent=4),
        encoding="utf-8"
    )


def main():
    observations = [
        load_json("observation_1.json"),
        load_json("observation_2.json")
    ]

    patient = load_json("patient.json")

    patient_id = patient["id"]
    patient_reference = f"Patient/{patient_id}"

    for index, obs in enumerate(observations, 1):
        if obs["resourceType"] != "Observation":
            raise ValueError("Expected Observation resource")

        if obs["status"] != "final":
            raise ValueError("Observation is not final")

        if obs["subject"]["reference"] != patient_reference:
            raise ValueError("Patient reference mismatch")

        if "effectiveDateTime" not in obs:
            raise ValueError("Observation time missing")

        obs["id"] = f"lab-LAB00001-{index}"
        save_json(f"observation_{index}.json", obs)

    timestamps = {
        obs["effectiveDateTime"] for obs in observations
    }

    if len(timestamps) != 1:
        raise ValueError(
            "Sample observations have different times"
        )

    report_time = timestamps.pop()

    diagnostic_report = {
        "resourceType": "DiagnosticReport",
        "id": "report-LAB00001",
        "identifier": [{
            "value": "LAB10001"
        }],
        "status": "final",
        "category": [{
            "coding": [{
                "system": "http://terminology.hl7.org/CodeSystem/v2-0074",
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
        "effectiveDateTime": report_time,
        "result": [
            {
                "reference": f"Observation/{obs['id']}"
            }
            for obs in observations
        ],
        "text": {
            "status": "generated",
            "div": (
                '<div xmlns="http://www.w3.org/1999/xhtml">'
                '<p>Complete blood count</p>'
                f'<p>Patient: {escape(patient_id)}</p>'
                '<p>Two laboratory observations</p>'
                '</div>'
            )
        }
    }

    save_json(
        "diagnostic_report.json",
        diagnostic_report
    )

    print("DiagnosticReport generated successfully!")
    print("Linked Observations:", len(observations))
    print("Patient reference:", patient_reference)
    print("Report saved to output/diagnostic_report.json")


if __name__ == "__main__":
    main()
