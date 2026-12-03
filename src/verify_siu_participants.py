
from pathlib import Path
import json

from fhir_client import get_resource


ROOT = Path(__file__).resolve().parent.parent

ADT_STATE_FILE = (
    ROOT / "output" / "unified_adt"
    / "recovery_test_state.json"
)

PRACTITIONER_ID = (
    "711ee575-9000-4f36-9741-0a186776da0b"
)

LOCATION_ID = (
    "00cb8c32-42a7-4387-b880-8a5d31afd341"
)


def has_identifier(resource, value, system=None):
    return any(
        item.get("value") == value
        and (
            system is None
            or item.get("system") == system
        )
        for item in resource.get("identifier", [])
    )


def main():
    print("Starting SIU participant verification...\n")

    state = json.loads(
        ADT_STATE_FILE.read_text(encoding="utf-8")
    )

    if not state.get("completed"):
        raise RuntimeError(
            "Referenced ADT pipeline is incomplete"
        )

    patient_id = state["server_patient_id"]

    patient = get_resource("Patient", patient_id)

    if patient.get("id") != patient_id:
        raise RuntimeError("Patient ID mismatch")

    if not has_identifier(
        patient,
        state["patient_id"],
        state["identifier_system"]
    ):
        raise RuntimeError(
            "Synthetic Patient identifier mismatch"
        )

    print("Firely Patient: VERIFIED")

    practitioner = get_resource(
        "Practitioner", PRACTITIONER_ID
    )

    if practitioner.get("id") != PRACTITIONER_ID:
        raise RuntimeError("Practitioner ID mismatch")

    if not has_identifier(practitioner, "D1001"):
        raise RuntimeError(
            "Practitioner source identifier mismatch"
        )

    print("Firely Practitioner: VERIFIED")

    location = get_resource(
        "Location", LOCATION_ID
    )

    if location.get("id") != LOCATION_ID:
        raise RuntimeError("Location ID mismatch")

    if location.get("resourceType") != "Location":
        raise RuntimeError("Unexpected resource type")

    if location.get("name") != "MEDSURG Room 302 Bed A":
        raise RuntimeError(
            "Location name does not match fixture"
        )

    print("Firely Location: VERIFIED")

    references = {
        "patient_reference": f"Patient/{patient_id}",
        "practitioner_reference": (
            f"Practitioner/{PRACTITIONER_ID}"
        ),
        "location_reference": (
            f"Location/{LOCATION_ID}"
        )
    }

    output = ROOT / "output" / "unified_siu"
    output.mkdir(parents=True, exist_ok=True)

    path = output / "verified_participants.json"

    path.write_text(
        json.dumps(references, indent=4),
        encoding="utf-8"
    )

    print("\nFHIR participant references prepared:")
    for kind, reference in references.items():
        print(f"{kind}: {reference}")

    print("\nSIU participant verification: PASS")
    print("No Firely or PostgreSQL writes performed.")


if __name__ == "__main__":
    main()
