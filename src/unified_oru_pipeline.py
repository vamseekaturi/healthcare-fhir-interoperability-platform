
from pathlib import Path
import json
import subprocess

from oru_resources import build_oru_resources, SAMPLE
from fhir_client import get_resource, FHIR_BASE_URL


ROOT = Path(__file__).resolve().parent.parent

OUTPUT = ROOT / "output" / "unified_oru"
OUTPUT.mkdir(parents=True, exist_ok=True)

ADT_STATE = (
    ROOT / "output" / "unified_adt"
    / "recovery_test_state.json"
)

VALIDATOR = ROOT / "tools" / "validator_cli.jar"


def load_patient_state():
    if not ADT_STATE.exists():
        raise FileNotFoundError(
            "Completed ADT recovery test state not found"
        )

    state = json.loads(
        ADT_STATE.read_text(encoding="utf-8")
    )

    if not state.get("completed"):
        raise RuntimeError(
            "Referenced ADT pipeline is not completed"
        )

    return state


def verify_patient(state):
    patient_id = state["server_patient_id"]

    patient = get_resource("Patient", patient_id)

    if patient.get("id") != patient_id:
        raise RuntimeError("Firely Patient ID mismatch")

    identifier_found = any(
        item.get("system") == state["identifier_system"]
        and item.get("value") == state["patient_id"]
        for item in patient.get("identifier", [])
    )

    if not identifier_found:
        raise RuntimeError(
            "Firely Patient identifier mismatch"
        )

    print("Existing synthetic Firely Patient: VERIFIED")

    return patient_id


def validate_resource(resource, filename):
    path = OUTPUT / filename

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
            f"{filename} validation failed:\n"
            + report[-3000:]
        )

    print(f"{filename}: VALIDATED")


def main():
    print("Starting unified ORU pipeline dry run...\n")

    state = load_patient_state()

    patient_id = verify_patient(state)

    message = SAMPLE.read_text(encoding="utf-8")

    control_id = (
        state["control_id"] + "-ORU"
    )

    result = build_oru_resources(
        message=message,
        patient_reference=f"Patient/{patient_id}",
        identifier_system=state["identifier_system"],
        control_id=control_id
    )

    source_id = result["source_patient_id"]

    if source_id != "P100001":
        raise RuntimeError(
            "Unexpected synthetic ORU sample Patient ID"
        )

    print("HL7 source Patient ID:", source_id)
    print("Linked synthetic Firely Patient:", patient_id)
    print("Synthetic test-fixture mapping: VERIFIED")

    observations = result["observations"]
    diagnostic_report = result["diagnostic_report"]

    if len(observations) != 2:
        raise RuntimeError(
            "Expected two sample Observations"
        )

    for index, observation in enumerate(
        observations, start=1
    ):
        validate_resource(
            observation,
            f"observation_{index}.json"
        )

    validate_resource(
        diagnostic_report,
        "diagnostic_report.json"
    )

    identifiers = [
        observation["identifier"][0]["value"]
        for observation in observations
    ]

    identifiers.append(
        diagnostic_report["identifier"][0]["value"]
    )

    if len(identifiers) != len(set(identifiers)):
        raise RuntimeError(
            "Duplicate FHIR identifiers detected"
        )

    if any(
        observation["subject"]["reference"]
        != f"Patient/{patient_id}"
        for observation in observations
    ):
        raise RuntimeError(
            "Observation Patient reference mismatch"
        )

    if (
        diagnostic_report["subject"]["reference"]
        != f"Patient/{patient_id}"
    ):
        raise RuntimeError(
            "DiagnosticReport Patient reference mismatch"
        )

    print("\nStable identifiers: PASS")
    print("Patient references: PASS")
    print("FHIR R4 validation: PASS")

    print("\nGenerated files:")
    for path in sorted(OUTPUT.glob("*.json")):
        print("-", path.name)

    print("\nUnified ORU dry run: PASS")
    print("No PostgreSQL or Firely writes performed.")


if __name__ == "__main__":
    main()
