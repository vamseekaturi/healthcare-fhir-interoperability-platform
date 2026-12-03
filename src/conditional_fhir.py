
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode

from fhir_client import FHIR_BASE_URL


def conditional_create(resource):
    resource_type = resource["resourceType"]

    identifiers = resource.get("identifier", [])

    if len(identifiers) != 1:
        raise ValueError(
            "Exactly one stable identifier is required"
        )

    identifier = identifiers[0]
    system = identifier.get("system")
    value = identifier.get("value")

    if not system or not value:
        raise ValueError(
            "Identifier system and value are required"
        )

    condition = urlencode({
        "identifier": f"{system}|{value}"
    })

    payload = dict(resource)
    payload.pop("id", None)

    request = Request(
        f"{FHIR_BASE_URL}/{resource_type}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/fhir+json",
            "Accept": "application/fhir+json",
            "Prefer": "return=representation",
            "If-None-Exist": condition
        },
        method="POST"
    )

    try:
        with urlopen(request, timeout=30) as response:
            status = response.status
            result = json.load(response)

    except HTTPError as error:
        details = error.read().decode(
            "utf-8", errors="replace"
        )
        raise RuntimeError(
            f"FHIR request failed: {error.code}: {details}"
        ) from error

    if status not in (200, 201):
        raise RuntimeError(
            f"Unexpected HTTP status: {status}"
        )

    if result.get("resourceType") != resource_type:
        raise RuntimeError("Unexpected resource type")

    resource_id = result.get("id")

    if not resource_id:
        raise RuntimeError("Server did not return an ID")

    if not any(
        item.get("system") == system
        and item.get("value") == value
        for item in result.get("identifier", [])
    ):
        raise RuntimeError(
            "Returned resource identifier mismatch"
        )

    return {
        "resource_type": resource_type,
        "resource_id": resource_id,
        "http_status": status,
        "created": status == 201
    }
