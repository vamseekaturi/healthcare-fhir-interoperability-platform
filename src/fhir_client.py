
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import json
import copy
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "output"

FHIR_BASE_URL = "https://server.fire.ly/r4"


def load_json(filename):
    with open(OUTPUT_DIR / filename, encoding="utf-8") as f:
        return json.load(f)


def send_request(method, resource_path, resource=None):
    url = f"{FHIR_BASE_URL}/{resource_path}"

    headers = {
        "Accept": "application/fhir+json",
        "Prefer": "return=representation"
    }

    data = None

    if resource is not None:
        headers["Content-Type"] = "application/fhir+json"
        data = json.dumps(resource).encode("utf-8")

    request = Request(
        url,
        data=data,
        headers=headers,
        method=method
    )

    try:
        with urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")

            result = json.loads(body) if body else None

            return {
                "status": response.status,
                "resource": result,
                "location": response.headers.get("Location")
            }

    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"FHIR API error {error.code}: {details}"
        ) from error


def create_resource(resource):
    resource_type = resource["resourceType"]
    payload = copy.deepcopy(resource)

    # POST create lets the server assign a new logical ID.
    payload.pop("id", None)

    response = send_request("POST", resource_type, payload)

    if response["status"] != 201:
        raise RuntimeError(
            f"Unexpected create status: {response['status']}"
        )

    created = response["resource"]

    if not isinstance(created, dict) or not created.get("id"):
        raise RuntimeError(
            "Server did not return a resource with an ID"
        )

    return created


def get_resource(resource_type, resource_id):
    response = send_request(
        "GET",
        f"{resource_type}/{resource_id}"
    )

    return response["resource"]


def main():
    print("Connecting to Firely FHIR Server...")

    metadata = send_request("GET", "metadata")["resource"]

    print("Server FHIR version:", metadata["fhirVersion"])

    if metadata["fhirVersion"] != "4.0.1":
        raise RuntimeError("FHIR R4 server required")

    patient = load_json("patient.json")
    encounter = load_json("encounter.json")

    # Never upload real patient information to a public sandbox.
    print("\nCreating Patient...")

    created_patient = create_resource(patient)
    patient_id = created_patient["id"]

    print("Patient created successfully!")
    print("Server Patient ID:", patient_id)

    # Reference the actual server-assigned Patient ID.
    encounter["subject"] = {
        "reference": f"Patient/{patient_id}"
    }

    print("\nCreating Encounter...")

    created_encounter = create_resource(encounter)
    encounter_id = created_encounter["id"]

    print("Encounter created successfully!")
    print("Server Encounter ID:", encounter_id)

    print("\nRetrieving Patient and Encounter...")

    saved_patient = get_resource("Patient", patient_id)
    saved_encounter = get_resource("Encounter", encounter_id)

    assert saved_patient["id"] == patient_id
    assert saved_encounter["id"] == encounter_id


    expected_relative = f"Patient/{patient_id}"
    expected_absolute = f"{FHIR_BASE_URL}/{expected_relative}"

    actual_reference = saved_encounter["subject"]["reference"]

    assert actual_reference in (
        expected_relative,
        expected_absolute
    ), (
        f"Patient reference mismatch: {actual_reference}"
    )


    print("Patient retrieval: PASS")
    print("Encounter retrieval: PASS")
    print("Patient-Encounter relationship: PASS")

    print("\nFHIR API integration successful!")

    print(
        "Patient URL:",
        f"{FHIR_BASE_URL}/Patient/{patient_id}"
    )

    print(
        "Encounter URL:",
        f"{FHIR_BASE_URL}/Encounter/{encounter_id}"
    )


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, URLError, KeyError, AssertionError) as e:
        print(f"\nERROR: {e}")
        sys.exit(1)
