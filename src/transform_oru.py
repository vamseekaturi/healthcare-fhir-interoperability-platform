from datetime import datetime
from pathlib import Path
from html import escape
import json

ROOT = Path(__file__).resolve().parent.parent


def get_field(fields, number):
    return fields[number] if len(fields) > number else ""


def main():
    input_file = ROOT / "hl7" / "samples" / "oru_r01.hl7"
    output_dir = ROOT / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    message = input_file.read_text(encoding="utf-8")

    patient_id = None
    observations = []

    segments = [
        line.split("|")
        for line in message.splitlines()
        if line.strip()
    ]

    for fields in segments:
        if fields[0] == "PID":
            patient_id = get_field(fields, 3).split("^")[0]

    if not patient_id:
        raise ValueError("Patient identifier missing")

    for fields in segments:
        if fields[0] != "OBX":
            continue

        if get_field(fields, 2) != "NM":
            raise ValueError("Only numeric OBX supported")

        code_parts = get_field(fields, 3).split("^")
        code = code_parts[0]
        name = code_parts[1] if len(code_parts) > 1 else code

        value = float(get_field(fields, 5))
        unit = get_field(fields, 6)

        observation_time = get_field(fields, 14)
        responsible_observer = get_field(fields, 16)

        if not observation_time:
            raise ValueError("OBX-14 observation time missing")

        if not responsible_observer:
            raise ValueError("OBX-16 responsible observer missing")

        effective_datetime = datetime.strptime(
            observation_time, "%Y%m%d%H%M%S%z"
        ).isoformat(timespec="seconds")

        observer_parts = responsible_observer.split("^")
        observer_id = observer_parts[0]

        observer_name = " ".join(
            part for part in observer_parts[2:3] +
            observer_parts[1:2] if part
        )

        if get_field(fields, 11) != "F":
            raise ValueError("Expected final result status")

        observation = {
            "resourceType": "Observation",
            "status": "final",

            "effectiveDateTime": effective_datetime,
            "performer": [
                {
                    "identifier": {
                        "value": observer_id
                    },
                    "display": observer_name
                }
            ],

            "category": [{
                "coding": [{
                    "system": "http://terminology.hl7.org/CodeSystem/observation-category",
                    "code": "laboratory",
                    "display": "Laboratory"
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
                "reference": f"Patient/{patient_id}"
            },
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
                    f'{escape(unit)}</p>'
                    '</div>'
                )
            }
        }

        observations.append(observation)

    if not observations:
        raise ValueError("No OBX segments found")

    for index, observation in enumerate(observations, 1):
        output_file = output_dir / f"observation_{index}.json"

        output_file.write_text(
            json.dumps(observation, indent=4),
            encoding="utf-8"
        )

        print(f"Observation {index} generated: {output_file}")

    print(f"\nTotal Observations: {len(observations)}")


if __name__ == "__main__":
    main()
