
from pathlib import Path
import json
from fhir_client import (
    FHIR_BASE_URL,
    load_json,
    create_resource,
    get_resource,
    send_request
)

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / "output" / "firely_sync.json"

PATIENT_ID = "3812a2a7-1c7b-4668-9801-7c26b6f8f463"
ENCOUNTER_ID = "5fb18c24-141a-4997-9c7d-889dd218abd8"


def save_state(state):
    STATE_FILE.write_text(
        json.dumps(state, indent=4),
        encoding="utf-8"
    )


def get_or_create(resource_type, filename, state):
    if resource_type in state:
        resource_id = state[resource_type]
        print(f"{resource_type} already recorded: {resource_id}")
        return resource_id

    resource = load_json(filename)
    created = create_resource(resource)
    resource_id = created["id"]

    state[resource_type] = resource_id
    save_state(state)

    print(f"{resource_type} created: {resource_id}")
    return resource_id


def main():
    state = (
        json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if STATE_FILE.exists()
        else {}
    )

    patient = get_resource("Patient", PATIENT_ID)
    encounter = get_resource("Encounter", ENCOUNTER_ID)

    assert patient["resourceType"] == "Patient"
    assert encounter["resourceType"] == "Encounter"
    assert encounter["subject"]["reference"].rstrip("/").endswith(
        f"/Patient/{PATIENT_ID}"
    )

    practitioner_id = get_or_create(
        "Practitioner", "practitioner.json", state
    )

    location_id = get_or_create(
        "Location", "location.json", state
    )

    encounter["participant"] = [{
        "individual": {
            "reference": f"Practitioner/{practitioner_id}"
        }
    }]

    encounter["location"] = [{
        "location": {
            "reference": f"Location/{location_id}"
        }
    }]

    response = send_request(
        "PUT",
        f"Encounter/{ENCOUNTER_ID}",
        encounter
    )

    print("Encounter update HTTP status:", response["status"])

    updated = get_resource("Encounter", ENCOUNTER_ID)

    expected_practitioner = f"Practitioner/{practitioner_id}"
    expected_location = f"Location/{location_id}"

    actual_practitioner = updated["participant"][0][
        "individual"
    ]["reference"]

    actual_location = updated["location"][0][
        "location"
    ]["reference"]

    def matches(actual, relative):
        return actual in (
            relative,
            f"{FHIR_BASE_URL}/{relative}"
        )

    assert matches(actual_practitioner, expected_practitioner)
    assert matches(actual_location, expected_location)

    get_resource("Practitioner", practitioner_id)
    get_resource("Location", location_id)

    print("Practitioner reference: PASS")
    print("Location reference: PASS")
    print("Both resources retrievable: PASS")
    print("Milestone 8 integration completed!")


if __name__ == "__main__":
    main()
