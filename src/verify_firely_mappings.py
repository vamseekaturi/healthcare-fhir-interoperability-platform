
from collections import Counter

from ingestion_tracker import connect_db
from fhir_client import FHIR_BASE_URL, get_resource


def matches(reference, resource_type, resource_id):
    relative = f"{resource_type}/{resource_id}"
    absolute = f"{FHIR_BASE_URL}/{relative}"
    return reference in (relative, absolute)


def main():
    print("Starting PostgreSQL-Firely verification...\n")

    with connect_db() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT
                    h.message_type,
                    f.resource_type,
                    f.fhir_resource_id,
                    f.fhir_server_url
                FROM fhir_resource_mappings f
                JOIN hl7_messages h
                    ON h.message_id = f.message_id
                WHERE h.source_system NOT LIKE
                    'SYNTHETIC_%'
                ORDER BY f.mapping_id
            """)

            mappings = cursor.fetchall()

    if len(mappings) != 8:
        raise RuntimeError(
            f"Expected 8 historical mappings, "
            f"found {len(mappings)}"
        )

    resources = {}
    counts = Counter()

    for message_type, resource_type, resource_id, server in mappings:
        if server.rstrip("/") != FHIR_BASE_URL:
            raise RuntimeError(
                f"Unexpected server URL for {resource_type}"
            )

        resource = get_resource(
            resource_type, resource_id
        )

        assert resource["resourceType"] == resource_type
        assert resource["id"] == resource_id

        key = (resource_type, resource_id)
        resources[key] = resource
        counts[resource_type] += 1

        print(f"{message_type} -> {resource_type}: PASS")

    def get_one(resource_type):
        found = [
            (resource_id, data)
            for (kind, resource_id), data in resources.items()
            if kind == resource_type
        ]

        if len(found) != 1:
            raise RuntimeError(
                f"Expected one {resource_type}"
            )

        return found[0]

    patient_id, _ = get_one("Patient")
    practitioner_id, _ = get_one("Practitioner")
    location_id, _ = get_one("Location")

    _, encounter = get_one("Encounter")
    _, report = get_one("DiagnosticReport")
    _, appointment = get_one("Appointment")

    assert matches(
        encounter["subject"]["reference"],
        "Patient", patient_id
    )

    assert matches(
        report["subject"]["reference"],
        "Patient", patient_id
    )

    observation_ids = [
        resource_id
        for resource_type, resource_id in resources
        if resource_type == "Observation"
    ]

    assert len(observation_ids) == 2

    for observation_id in observation_ids:
        observation = resources[
            ("Observation", observation_id)
        ]

        assert matches(
            observation["subject"]["reference"],
            "Patient", patient_id
        )

        assert any(
            matches(result["reference"],
                    "Observation", observation_id)
            for result in report["result"]
        )

    participants = [
        item["actor"].get("reference", "")
        for item in appointment["participant"]
    ]

    for kind, resource_id in [
        ("Patient", patient_id),
        ("Practitioner", practitioner_id),
        ("Location", location_id)
    ]:
        assert any(
            matches(ref, kind, resource_id)
            for ref in participants
        )

    print("\nResource retrieval: PASS")
    print("Patient-Encounter relationship: PASS")
    print("Laboratory report relationships: PASS")
    print("Appointment participant relationships: PASS")
    print("\nPostgreSQL-Firely integration: PASS")


if __name__ == "__main__":
    main()
