
from fhir_client import send_request


def main():
    print("Checking Firely Server capabilities...\n")

    response = send_request("GET", "metadata")
    metadata = response["resource"]

    print("FHIR version:", metadata["fhirVersion"])

    required_types = [
        "Patient",
        "Encounter",
        "Observation",
        "DiagnosticReport",
        "Appointment"
    ]

    capabilities = {}

    for rest in metadata.get("rest", []):
        if rest.get("mode") != "server":
            continue

        for resource in rest.get("resource", []):
            resource_type = resource["type"]

            if resource_type not in required_types:
                continue

            interactions = {
                item["code"]
                for item in resource.get("interaction", [])
            }

            conditional_create = resource.get(
                "conditionalCreate", False
            )

            capabilities[resource_type] = {
                "create": "create" in interactions,
                "read": "read" in interactions,
                "update": "update" in interactions,
                "conditional_create": conditional_create
            }

    for resource_type in required_types:
        print(f"\nResource: {resource_type}")

        result = capabilities.get(resource_type)

        if result is None:
            print("Not advertised by server")
            continue

        for capability, supported in result.items():
            print(
                f"  {capability}: "
                f"{'YES' if supported else 'NO'}"
            )

    print("\nCapability inspection completed.")


if __name__ == "__main__":
    main()
