
from pathlib import Path
import json

from conditional_fhir import conditional_create
from fhir_client import get_resource


ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / "output" / "conditional_test.json"


def main():
    if not STATE_FILE.exists():
        raise FileNotFoundError(
            "conditional_test.json is missing"
        )

    state = json.loads(
        STATE_FILE.read_text(encoding="utf-8")
    )

    expected_id = state["patient_id"]

    patient = {
        "resourceType": "Patient",
        "identifier": [
            {
                "system": state["system"],
                "value": state["value"]
            }
        ],
        "name": [
            {
                "family": "SYNTHETIC",
                "given": ["TEST"]
            }
        ],
        "text": {
            "status": "generated",
            "div": (
                '<div xmlns="http://www.w3.org/1999/xhtml">'
                '<p>Synthetic Test Patient</p>'
                '</div>'
            )
        }
    }

    print("Testing reusable conditional FHIR client...")

    result = conditional_create(patient)

    print("HTTP Status:", result["http_status"])
    print("Returned Patient ID:", result["resource_id"])

    assert result["http_status"] == 200
    assert result["created"] is False
    assert result["resource_id"] == expected_id

    print("Existing Patient reused: PASS")

    saved = get_resource(
        "Patient",
        result["resource_id"]
    )

    assert saved["resourceType"] == "Patient"
    assert saved["id"] == expected_id

    print("Patient retrieval: PASS")
    print("Duplicate prevention: PASS")

    print("\nReusable conditional FHIR client: PASS")


if __name__ == "__main__":
    main()
