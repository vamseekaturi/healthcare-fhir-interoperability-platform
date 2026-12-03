
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode
from uuid import uuid4
import json
import sys

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / "output" / "conditional_test.json"
BASE_URL = "https://server.fire.ly/r4"


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(state, indent=4),
        encoding="utf-8"
    )


def load_state():
    if STATE_FILE.exists():
        return json.loads(
            STATE_FILE.read_text(encoding="utf-8")
        )

    state = {
        "system": f"urn:uuid:{uuid4()}",
        "value": "CONDITIONAL-TEST-001"
    }

    save_state(state)
    return state


def main():
    state = load_state()

    patient = {
        "resourceType": "Patient",
        "identifier": [{
            "system": state["system"],
            "value": state["value"]
        }],
        "name": [{
            "family": "SYNTHETIC",
            "given": ["TEST"]
        }],
        "text": {
            "status": "generated",
            "div": (
                '<div xmlns="http://www.w3.org/1999/xhtml">'
                '<p>Synthetic Test Patient</p>'
                '</div>'
            )
        }
    }

    condition = urlencode({
        "identifier": (
            state["system"] + "|" + state["value"]
        )
    })

    print("Conditional-create test")
    print("Identifier:", state["value"])

    if "--execute" not in sys.argv:
        print("DRY RUN: No resource uploaded.")
        print("Run with --execute to perform the test.")
        return

    request = Request(
        f"{BASE_URL}/Patient",
        data=json.dumps(patient).encode("utf-8"),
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
            f"Firely HTTP {error.code}: {details}"
        ) from error

    if status not in (200, 201):
        raise RuntimeError(
            f"Unexpected HTTP status: {status}"
        )

    patient_id = result.get("id")

    if not patient_id:
        raise RuntimeError("No Patient ID returned")

    previous_id = state.get("patient_id")

    if previous_id and previous_id != patient_id:
        raise RuntimeError(
            "Duplicate prevention check failed: "
            "server returned a different Patient ID"
        )

    state["patient_id"] = patient_id
    save_state(state)

    print("HTTP status:", status)
    print("Patient ID:", patient_id)

    if status == 201:
        print("Result: New Patient created")
    else:
        print("Result: Existing Patient reused")

    print("Conditional create: PASS")


if __name__ == "__main__":
    main()
