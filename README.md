# Healthcare Interoperability Platform — HL7 v2 to FHIR R4

A **Python-based, Dockerized healthcare interoperability prototype** that transforms legacy HL7 v2 clinical messages into **FHIR R4** resources. The project demonstrates clinical data transformation, REST-based FHIR integration, PostgreSQL ingestion tracking, duplicate-prevention strategies, and recovery from interrupted processing.

> **Project status:** Local prototype developed and tested with **synthetic healthcare messages**. Core transformations, FHIR validation, Firely API operations, PostgreSQL connectivity, and selected recovery scenarios have been demonstrated. A single fully automated Docker end-to-end workflow, production security, AWS deployment, and Snowflake integration are **not yet implemented or verified**.

## Overview

Healthcare applications often exchange data through HL7 v2 messages, while modern interoperability services expose structured data through FHIR APIs. This project bridges the formats for three illustrative workflows:

| HL7 v2 message | Example event | FHIR R4 output |
| --- | --- | --- |
| `ADT^A01` | Patient admission | `Patient`, `Encounter` |
| `ORU^R01` | Laboratory results | `Observation`, `DiagnosticReport` |
| `SIU^S12` | Appointment scheduling | `Appointment` (with Patient, Practitioner, and Location references) |

### Architecture

```mermaid
flowchart TD
    A["Synthetic HL7 v2 messages<br/>ADT / ORU / SIU"] --> B["Python parsing and transformation"]
    B --> C["FHIR R4 resources"]
    C --> D["FHIR validation"]
    D --> E["Firely FHIR Server<br/>REST API"]
    B --> F["PostgreSQL<br/>ingestion status, mappings, audit logs"]
    E --> F
    B --> G["Persistent local output<br/>and recovery state"]
```

## Key Features

- **HL7 v2 processing:** Parses synthetic admission, laboratory, and appointment messages.
- **FHIR R4 transformation:** Builds Patient, Encounter, Observation, DiagnosticReport, and Appointment resources.
- **FHIR server integration:** Demonstrates resource creation, lookup, and reference verification against a Firely FHIR endpoint.
- **PostgreSQL tracking:** Records message processing status, resource mappings, and pipeline audit events.
- **Resumable processing:** Includes retry/recovery logic, conditional resource creation, and mapping reconciliation, tested in selected local scenarios.
- **FHIR validation:** Uses the official Java-based FHIR Validator CLI with FHIR R4 (`4.0.1`).
- **Docker support:** Packages the Python application, with named volumes available for persistent generated files and state.

## Technology Stack

| Area | Technologies |
| --- | --- |
| Application | Python, JSON, HL7 v2 |
| Interoperability | FHIR R4, REST APIs, Firely FHIR Server |
| Database | PostgreSQL, Psycopg |
| Validation | Java 21, HL7 FHIR Validator CLI |
| Containerization | Docker |
| Version control | Git, GitHub |

## Repository Layout

```text
healthcare-fhir-interoperability-platform/
├── hl7/
│   └── samples/
│       ├── adt_a01.hl7
│       ├── oru_r01.hl7
│       └── siu_s12.hl7
├── src/
│   ├── transform_adt.py
│   ├── transform_oru.py
│   ├── transform_siu.py
│   ├── transform_diagnostic_report.py
│   ├── unified_adt_pipeline.py
│   ├── sync_oru_pipeline.py
│   ├── sync_siu_pipeline.py
│   ├── fhir_client.py
│   ├── ingestion_tracker.py
│   ├── conditional_fhir.py
│   ├── resource_mapping.py
│   └── ...
├── tests/
│   └── test_resources.py
├── tools/                   # Place validator_cli.jar here locally
├── output/                  # Generated locally; ignored by Git
├── Dockerfile
├── requirements.txt
├── .dockerignore
├── .gitignore
└── README.md
```

## Getting Started

### Prerequisites

- Python and `pip`
- Java (for the FHIR Validator CLI)
- Docker Desktop (optional, for containerized runs)
- PostgreSQL and a FHIR R4 server (only for integration workflows)

The integrated pipelines require the correct database schema, permissions, and Firely server configuration. The quick-start below demonstrates **local transformation and resource checks** without requiring database writes or FHIR uploads.

### 1. Clone the repository

```bash
git clone https://github.com/vamseekaturi/healthcare-fhir-interoperability-platform.git
cd healthcare-fhir-interoperability-platform
```

### 2. Set up Python

**Windows PowerShell:**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 3. Generate example resources locally

```bash
python src/transform_adt.py
python src/transform_oru.py
python src/transform_diagnostic_report.py
python src/transform_siu.py
```

The sample scripts generate FHIR JSON files under `output/`. Run the ADT transformation first because the appointment transformation uses the generated Patient resource.

### 4. Run the existing resource check

```bash
python tests/test_resources.py
```

Expected assertions:

```text
Patient resource: PASS
Encounter resource: PASS
Patient-Encounter relationship: PASS
```

> **Testing note:** `tests/test_resources.py` is currently a standalone assertion script with a `main()` function, not a pytest-discovered test suite. Running `pytest tests -v` may collect zero tests; use the command above.

## FHIR Validator Setup

The official FHIR Validator CLI is **not committed** to this repository because the JAR exceeds GitHub's 100 MB single-file limit.

1. Obtain the official HL7 FHIR Validator CLI from the [HL7 FHIR Validator documentation](https://confluence.hl7.org/display/FHIR/Using+the+FHIR+Validator).
2. Save the JAR as `tools/validator_cli.jar`.
3. Ensure `java -version` works.
4. Generate a FHIR JSON resource, then validate it:

```bash
java -jar tools/validator_cli.jar output/patient.json -version 4.0.1 -tx n/a
```

`-tx n/a` disables terminology-server verification. Resources can therefore pass structural checks while reporting warnings for UCUM units and other externally defined codes.

## Docker

With `tools/validator_cli.jar` available locally:

```bash
docker build -t healthcare-fhir:local .
docker volume create healthcare-fhir-output-dev
docker run --rm -v healthcare-fhir-output-dev:/app/output healthcare-fhir:local python3 src/transform_adt.py
docker run --rm -v healthcare-fhir-output-dev:/app/output healthcare-fhir:local python3 src/transform_oru.py
```

A named Docker volume allows generated files to survive container removal. The current Dockerfile copies the local `tools/` directory, so the validator JAR must be installed locally **before building** an image that needs validator-dependent pipeline operations.

> Do not run integration pipelines with `--execute` unless the FHIR server, PostgreSQL schema, environment variables, synthetic identifiers, and persistent state have been reviewed. These commands can create remote resources and database records.

## PostgreSQL and FHIR Integration

The application's PostgreSQL connection helper reads configuration from environment variables:

| Variable | Purpose |
| --- | --- |
| `PGHOST` | PostgreSQL server hostname |
| `PGPORT` | PostgreSQL port (typically `5432`) |
| `PGDATABASE` | Database name |
| `PGUSER` | Database user |
| `PGPASSWORD` | Database password |

The project uses database tables including `hl7_messages`, `fhir_resource_mappings`, and `pipeline_audit_logs`. A prepared database schema and accessible FHIR server are required for the integration pipelines; they are **not provisioned automatically** by the quick-start commands above.

Never commit passwords, tokens, private keys, connection secrets, or real patient data. Use synthetic messages only with public FHIR test servers.

## Validation and Demonstrated Results

The following have been exercised during local development:

- Patient and Encounter transformation and relationship checks: **PASS**.
- Appointment generation with three participants: **PASS**.
- FHIR R4 structural validation of Patient, Encounter, Appointment, and DiagnosticReport: **zero errors and zero warnings** in the tested runs.
- FHIR R4 structural validation of two laboratory Observations: **zero errors; one terminology-related warning each** with `-tx n/a`.
- DiagnosticReport structure: **two Observation references verified** in local JSON.
- Docker persistence: resource files written in one container were read in another.
- Docker-to-PostgreSQL connection and read-only verification of a completed sample message: **PASS**.
- Firely FHIR API resource synchronization and selected retry/recovery scenarios: tested during local development.

These results are specific to the tested synthetic scenarios. They do **not** establish production readiness, comprehensive interoperability conformance, or complete end-to-end deployment validation.

## Current Limitations / Future Work

- Automate a fresh, isolated ADT → ORU → SIU end-to-end Docker integration run.
- Improve reproducible setup of PostgreSQL schema and test fixtures.
- Add automated test discovery and CI workflows.
- Implement SMART on FHIR / OAuth 2.0 authorization and production-grade security controls.
- Deploy to AWS with appropriate secrets management, storage, monitoring, and network controls.
- Explore Snowflake integration for analytics.

## Data and Security

**For learning and portfolio demonstration only.** The repository is intended to contain synthetic HL7 messages. Do not submit real protected health information (PHI) to a public test FHIR server or commit sensitive clinical data to GitHub. Review all tracked content before sharing a public repository.

## Author

**Vamsee Krishna Katuri**  
[GitHub](https://github.com/vamseekaturi)
