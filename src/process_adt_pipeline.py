
from pathlib import Path
from uuid import uuid4
import json
import subprocess

from ingestion_tracker import (
    register_message,
    update_status
)
from transform_adt import (
    read_hl7,
    parse_hl7,
    convert_patient,
    convert_encounter
)

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output" / "pipeline_test"
VALIDATOR = ROOT / "tools" / "validator_cli.jar"


def validate_resource(path):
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
        timeout=180,
        check=False
    )

    output = result.stdout + result.stderr

    if result.returncode != 0:
        raise RuntimeError(
            f"FHIR validation failed: {path.name}\n"
            + output[-2000:]
        )

    if "Success: 0 errors, 0 warnings" not in output:
        raise RuntimeError(
            f"FHIR validation findings: {path.name}\n"
            + output[-2000:]
        )

    print(f"{path.name} validation: PASS")


def main():
    message = read_hl7(
        ROOT / "hl7" / "samples" / "adt_a01.hl7"
    )

    # Create a distinct synthetic test event on each run.
    control_id = "TEST-" + uuid4().hex[:12]
    synthetic_patient_id = "TEST" + uuid4().hex[:12]

    lines = message.splitlines()
    updated_lines = []

    for line in lines:
        fields = line.split("|")

        if fields[0] == "MSH":
            fields[9] = control_id

        elif fields[0] == "PID":
            fields[3] = (
                synthetic_patient_id
                + "^^^MAIN_HOSPITAL^MR"
            )
            fields[5] = "TEST^PATIENT"
            fields[7] = "20000101"
            fields[11] = "1 TEST ST^^TEST CITY^GA^00000^USA"

        elif fields[0] == "PV1":
            if len(fields) > 7:
                fields[7] = "DTEST1^TEST^DOCTOR"

        updated_lines.append("|".join(fields))

    message = "\r".join(updated_lines) + "\r"

    message_id = register_message(
        control_id,
        "ADT^A01",
        "SYNTHETIC_PIPELINE_TEST"
    )

    print("HL7 message registered:", message_id)

    update_status(message_id, "PROCESSING")

    try:
        segments = parse_hl7(message)

        patient = convert_patient(segments)
        patient["id"] = synthetic_patient_id

        encounter = convert_encounter(
            segments, patient
        )
        encounter["id"] = "enc-" + control_id

        OUTPUT.mkdir(parents=True, exist_ok=True)

        patient_path = OUTPUT / "patient.json"
        encounter_path = OUTPUT / "encounter.json"

        for path, resource in [
            (patient_path, patient),
            (encounter_path, encounter)
        ]:
            path.write_text(
                json.dumps(resource, indent=4),
                encoding="utf-8"
            )

        print("FHIR transformation: PASS")

        validate_resource(patient_path)
        validate_resource(encounter_path)

        update_status(
            message_id,
            "COMPLETED",
            "ADT transformation and validation passed"
        )

        print("\nADT pipeline test: PASS")

    except Exception as error:
        update_status(
            message_id,
            "FAILED",
            f"{type(error).__name__}: {str(error)[:500]}"
        )
        raise


if __name__ == "__main__":
    main()
