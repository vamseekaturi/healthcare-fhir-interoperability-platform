
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import json

BASE_URL = "https://server.fire.ly/r4"

PATIENT_ID = "3812a2a7-1c7b-4668-9801-7c26b6f8f463"
ENCOUNTER_ID = "5fb18c24-141a-4997-9c7d-889dd218abd8"


def fetch_resource(resource_type, resource_id):
    url = f"{BASE_URL}/{resource_type}/{resource_id}"

    request = Request(
        url,
        headers={"Accept": "application/fhir+json"}
    )

    try:
        with urlopen(request, timeout=30) as response:
            data = json.load(response)
            print(f"\n{resource_type} HTTP Status: {response.status}")
            print(f"Resource Type: {data.get('resourceType')}")
            print(f"Resource ID: {data.get('id')}")
            return data

    except HTTPError as error:
        print(f"HTTP Error: {error.code}")
        print(error.read().decode("utf-8", errors="replace"))
        raise

    except URLError as error:
        print(f"Connection Error: {error.reason}")
        raise


def main():
    print("Checking Patient...")
    patient = fetch_resource("Patient", PATIENT_ID)

    print("\nChecking Encounter...")
    encounter = fetch_resource("Encounter", ENCOUNTER_ID)

    print("\nChecking Patient-Encounter relationship...")

    expected_reference = f"Patient/{PATIENT_ID}"

    actual_reference = encounter.get(
        "subject", {}
    ).get("reference")

    print("Expected reference:", expected_reference)
    print("Actual reference:", actual_reference)

    print("\nVerification results:")

    print(
        "Patient ID:",
        "PASS" if patient.get("id") == PATIENT_ID else "FAIL"
    )

    print(
        "Encounter ID:",
        "PASS" if encounter.get("id") == ENCOUNTER_ID else "FAIL"
    )

    print(
    "Patient-Encounter relationship:",
    "PASS" if actual_reference in (
        expected_reference,
        f"{BASE_URL}/{expected_reference}"
    )
    else "CHECK REQUIRED"
)


if __name__ == "__main__":
    main()
