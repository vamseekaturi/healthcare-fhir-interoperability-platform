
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
OUTPUT = ROOT / "output"

CARE_STATE = OUTPUT / "firely_sync.json"
APPOINTMENT_STATE = OUTPUT / "firely_appointment_sync.json"

PATIENT_ID = "3812a2a7-1c7b-4668-9801-7c26b6f8f463"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, data):
    path.write_text(
        json.dumps(data, indent=4),
        encoding="utf-8"
    )


def reference_matches(actual, resource_type, resource_id):
    relative = f"{resource_type}/{resource_id}"
    absolute = f"{FHIR_BASE_URL}/{relative}"
    return actual in (relative, absolute)


def main():
    print("Starting FHIR Appointment synchronization...")

    if not CARE_STATE.exists():
        raise FileNotFoundError(
            "Run sync_care_team.py first."
        )

    care_state = read_json(CARE_STATE)

    practitioner_id = care_state["Practitioner"]
    location_id = care_state["Location"]

    patient = get_resource("Patient", PATIENT_ID)
    practitioner = get_resource("Practitioner", practitioner_id)
    location = get_resource("Location", location_id)

    assert patient["resourceType"] == "Patient"
    assert practitioner["resourceType"] == "Practitioner"
    assert location["resourceType"] == "Location"

    print("Existing Patient: PASS")
    print("Existing Practitioner: PASS")
    print("Existing Location: PASS")

    appointment = copy.deepcopy(
        load_json("appointment.json")
    )

    references = [
        ("Patient", PATIENT_ID),
        ("Practitioner", practitioner_id),
        ("Location", location_id)
    ]

    for participant, (resource_type, resource_id) in zip(
        appointment["participant"], references
    ):
        participant["actor"]["reference"] = (
            f"{resource_type}/{resource_id}"
        )

    state = (
        read_json(APPOINTMENT_STATE)
        if APPOINTMENT_STATE.exists()
        else {}
    )

    if "appointment_id" in state:
        appointment_id = state["appointment_id"]
        print("Reusing existing Appointment:", appointment_id)
    else:
        print("\nCreating Appointment on Firely Server...")

        created = create_resource(appointment)
        appointment_id = created["id"]

        state["appointment_id"] = appointment_id
        save_json(APPOINTMENT_STATE, state)

        print("Appointment created:", appointment_id)

    print("\nRetrieving Appointment...")

    saved = get_resource("Appointment", appointment_id)

    assert saved["resourceType"] == "Appointment"
    assert saved["id"] == appointment_id
    assert saved["status"] == "booked"
    assert len(saved["participant"]) == 3

    actual_references = [
        p["actor"]["reference"]
        for p in saved["participant"]
    ]

    for resource_type, resource_id in references:
        assert any(
            reference_matches(
                ref, resource_type, resource_id
            )
            for ref in actual_references
        ), f"{resource_type} reference mismatch"

        print(f"{resource_type} reference: PASS")

    print("Appointment retrieval: PASS")
    print("Appointment status: PASS")

    print("\nMilestone 13 completed successfully!")
    print(
        "Appointment URL:",
        f"{FHIR_BASE_URL}/Appointment/{appointment_id}"
    )


if __name__ == "__main__":
    main()
