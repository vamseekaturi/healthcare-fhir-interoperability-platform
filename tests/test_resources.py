
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output"

def load_resource(filename):
    with open(OUTPUT / filename, encoding="utf-8") as file:
        return json.load(file)

def main():
    patient = load_resource("patient.json")
    encounter = load_resource("encounter.json")

    assert patient["resourceType"] == "Patient"
    assert encounter["resourceType"] == "Encounter"

    assert "id" in patient, "Patient ID is missing"
    assert (
        encounter["subject"]["reference"]
        == f"Patient/{patient['id']}"
    ), "Encounter does not reference the Patient"

    assert encounter["status"] == "in-progress"

    print("Patient resource: PASS")
    print("Encounter resource: PASS")
    print("Patient-Encounter relationship: PASS")

if __name__ == "__main__":
    main()
