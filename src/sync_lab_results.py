
from pathlib import Path
import json
import copy

from fhir_client import (
    FHIR_BASE_URL,
    load_json,
    create_resource,
    get_resource
)

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / "output" / "firely_lab_sync.json"

PATIENT_ID = "3812a2a7-1c7b-4668-9801-7c26b6f8f463"


def save_state(state):
    STATE_FILE.write_text(
        json.dumps(state, indent=4),
        encoding="utf-8"
    )


def reference_matches(actual, resource_type, resource_id):
    relative = f"{resource_type}/{resource_id}"
    absolute = f"{FHIR_BASE_URL}/{relative}"

    return actual in (relative, absolute)


def get_or_create(key, resource, state):
    resource_type = resource["resourceType"]

    if key in state:
        resource_id = state[key]
        existing = get_resource(resource_type, resource_id)

        if existing.get("id") != resource_id:
            raise RuntimeError(
                f"Saved resource ID mismatch: {key}"
            )

        print(f"Reusing {key}: {resource_id}")
        return resource_id

    created = create_resource(resource)
    resource_id = created["id"]

    state[key] = resource_id
    save_state(state)

    print(f"Created {key}: {resource_id}")
    return resource_id


def main():
    state = (
        json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if STATE_FILE.exists()
        else {}
    )

    patient = get_resource("Patient", PATIENT_ID)

    assert patient["resourceType"] == "Patient"
    print("Existing Patient verified: PASS")

    observation_ids = []

    for index in (1, 2):
        observation = copy.deepcopy(
            load_json(f"observation_{index}.json")
        )

        observation["subject"] = {
            "reference": f"Patient/{PATIENT_ID}"
        }

        key = f"observation_{index}"

        observation_id = get_or_create(
            key, observation, state
        )

        observation_ids.append(observation_id)

    report = copy.deepcopy(
        load_json("diagnostic_report.json")
    )

    report["subject"] = {
        "reference": f"Patient/{PATIENT_ID}"
    }

    report["result"] = [
        {
            "reference": f"Observation/{obs_id}"
        }
        for obs_id in observation_ids
    ]

    report_id = get_or_create(
        "diagnostic_report", report, state
    )

    print("\nRetrieving saved resources...")

    for index, observation_id in enumerate(
        observation_ids, 1
    ):
        saved = get_resource(
            "Observation", observation_id
        )

        assert saved["resourceType"] == "Observation"
        assert reference_matches(
            saved["subject"]["reference"],
            "Patient",
            PATIENT_ID
        )

        print(f"Observation {index}: PASS")

    saved_report = get_resource(
        "DiagnosticReport", report_id
    )

    assert reference_matches(
        saved_report["subject"]["reference"],
        "Patient",
        PATIENT_ID
    )

    actual_refs = [
        item["reference"]
        for item in saved_report["result"]
    ]

    assert len(actual_refs) == len(observation_ids)

    for observation_id in observation_ids:
        assert any(
            reference_matches(
                ref, "Observation", observation_id
            )
            for ref in actual_refs
        )

    print("DiagnosticReport retrieval: PASS")
    print("Patient reference: PASS")
    print("Observation references: PASS")

    print("\nMilestone 11 completed successfully!")

    print(
        "DiagnosticReport URL:",
        f"{FHIR_BASE_URL}/DiagnosticReport/{report_id}"
    )


if __name__ == "__main__":
    main()
