from pathlib import Path
import json
import pytest

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output"


def load_resource(filename):
    with open(OUTPUT / filename, encoding="utf-8") as file:
        return json.load(file)


@pytest.fixture(scope="module")
def patient():
    return load_resource("patient.json")


@pytest.fixture(scope="module")
def encounter():
    return load_resource("encounter.json")


def test_patient_resource_type(patient):
    assert patient["resourceType"] == "Patient"


def test_encounter_resource_type(encounter):
    assert encounter["resourceType"] == "Encounter"


def test_patient_identifier(patient):
    assert patient.get("id"), "Patient ID is missing"


def test_patient_encounter_relationship(patient, encounter):
    assert (
        encounter["subject"]["reference"]
        == f"Patient/{patient['id']}"
    ), "Encounter does not reference the Patient"


def test_encounter_status(encounter):
    assert encounter["status"] == "in-progress"