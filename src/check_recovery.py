
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode
import json

from ingestion_tracker import connect_db
from fhir_client import FHIR_BASE_URL

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = (
    ROOT / "output" / "unified_adt" / "pipeline_state.json"
)


def search_by_identifier(resource_type, system, value):
    query = urlencode({
        "identifier": f"{system}|{value}",
        "_count": "100"
    })

    url = f"{FHIR_BASE_URL}/{resource_type}?{query}"

    request = Request(
        url,
        headers={"Accept": "application/fhir+json"}
    )

    with urlopen(request, timeout=30) as response:
        bundle = json.load(response)

    if bundle.get("resourceType") != "Bundle":
        raise RuntimeError("Expected FHIR Bundle")

    if bundle.get("type") != "searchset":
        raise RuntimeError("Expected searchset Bundle")

    if any(
        link.get("relation") == "next"
        for link in bundle.get("link", [])
    ):
        raise RuntimeError(
            "Multiple search pages found; manual review required"
        )

    matches = []

    for entry in bundle.get("entry", []):
        resource = entry.get("resource", {})

        if resource.get("resourceType") != resource_type:
            continue

        if any(
            item.get("system") == system
            and item.get("value") == value
            for item in resource.get("identifier", [])
        ):
            matches.append(resource)

    if len(matches) != 1:
        raise RuntimeError(
            f"{resource_type}: expected exactly one match, "
            f"found {len(matches)}"
        )

    return matches[0]["id"]


def main():
    state = json.loads(
        STATE_FILE.read_text(encoding="utf-8")
    )

    system = state["identifier_system"]

    print("Starting read-only recovery verification...")

    patient_id = search_by_identifier(
        "Patient",
        system,
        state["patient_id"]
    )

    encounter_id = search_by_identifier(
        "Encounter",
        system,
        state["control_id"]
    )

    print("Patient found by stable identifier: PASS")
    print("Encounter found by stable identifier: PASS")

    assert patient_id == state["server_patient_id"]
    assert encounter_id == state["server_encounter_id"]

    print("Local state reconciliation: PASS")

    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT
                    h.processing_status,
                    f.resource_type,
                    f.fhir_resource_id
                FROM hl7_messages h
                JOIN fhir_resource_mappings f
                    ON h.message_id = f.message_id
                WHERE h.message_id = %s
            """, (state["message_id"],))

            rows = cursor.fetchall()

    assert rows
    assert all(row[0] == "COMPLETED" for row in rows)

    mappings = {
        resource_type: resource_id
        for _, resource_type, resource_id in rows
    }

    assert len(rows) == 2
    assert mappings["Patient"] == patient_id
    assert mappings["Encounter"] == encounter_id

    print("PostgreSQL mapping reconciliation: PASS")

    print("\nRecovery verification: PASS")
    print("No database or Firely changes were made.")


if __name__ == "__main__":
    main()
