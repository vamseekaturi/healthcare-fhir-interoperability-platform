# CareBridge — Healthcare Interoperability & Data Quality

**HL7 v2 → FHIR R4 | Clinical data quality | Observability | Resumable ingestion**

CareBridge is a Python-based healthcare interoperability prototype that checks incoming HL7 v2 messages against lightweight, configurable data-quality profiles, transforms supported workflows into FHIR R4 resources, and tracks processing outcomes in PostgreSQL.

The goal is not just to convert messages, but to make invalid input, processing failures, resource mappings, and recovery observable.

> Local portfolio project using synthetic test workloads. Not a clinical decision-support system, a production-ready integration engine, or a complete HL7/FHIR conformance validator.

## Demonstration results

| Metric | Observed result |
| --- | ---: |
| Automated pytest checks | 43 passed |
| Synthetic benchmark validation attempts | 10,000 |
| Accepted / rejected | 8,000 / 2,000 |
| Expected outcome and rule matches | 10,000 / 10,000 |
| False accepts / false rejects in the injected test cases | 0 / 0 |
| Mean / P95 / P99 validator duration | 0.004 / 0.006 / 0.007 ms |
| Validation loop wall time | 0.053 s |
| PostgreSQL event persistence wall time | 0.633 s |

The benchmark uses a fixed seed, three supported message profiles, and a deliberately injected 20% invalid-message rate. These are measurements from one local synthetic run, not guaranteed performance. Validation timings exclude fixture generation, database persistence, FHIR resource transformation and delivery. The 10,000-event workload did **not** send resources to Firely or register messages in the ingestion tracking table. Detection results apply only to the tested rules and injected defects.

Separately, a named synthetic ADT integration run was verified as **ACCEPTED** by the quality gate and **COMPLETED** in PostgreSQL with Patient and Encounter resource mappings. Completed-run replay was also exercised.

## Architecture

```mermaid
flowchart TD
    A["Synthetic ADT / ORU / SIU fixtures"] --> W["Validation-only workload generator"]
    W --> Q["Shared profile-based quality validator"]
    Q -->|Optional benchmark persistence| E["PostgreSQL: quality events"]
    B["Synthetic ADT integration input"] --> G["ADT quality gate: shared validator"]
    G -->|Rejected| R["Stop before transformation"]
    G -->|Accepted| T["HL7 parsing and FHIR transformation"]
    G -->|Execution-mode outcome| E
    T --> V["FHIR R4 Validator CLI"]
    V -->|Execute only| F["Firely FHIR REST API"]
    F --> M["PostgreSQL: ingestion tracking, mappings, audit events"]
    T --> S["Local output and recovery state"]
    E --> D["Streamlit CareBridge dashboard"]
    M --> D
    E --> N["Threshold monitor"]
    N --> L["Local JSONL alert history"]
    L --> D
    O["Existing ORU and SIU sync pipelines"] --> F
```

The ADT pipeline integrates the quality gate before transformation. ORU and SIU are supported by the shared quality validator and benchmark, and have existing FHIR synchronization workflows. Equivalent quality-gate integration into the ORU and SIU synchronization paths remains future work.

## Supported workflows

| HL7 v2 message | Example workflow | FHIR R4 output |
| --- | --- | --- |
| `ADT^A01` | Patient admission | Patient, Encounter |
| `ORU^R01` | Laboratory results | Observation, DiagnosticReport |
| `SIU^S12` | Appointment scheduling | Appointment with participant references |

### Data quality rules

| Rule | Check |
| --- | --- |
| DQ001 | Missing or malformed MSH header |
| DQ002 | Unsupported encoding characters |
| DQ003 | Missing or unsupported message profile |
| DQ004 | Missing message control ID |
| DQ005 | Missing PID segment |
| DQ006 | Missing patient identifier |
| DQ101 | Missing OBR segment |
| DQ102 | Missing OBX segment |
| DQ103 | Missing observation code, including repeated OBX segments |
| DQ201 | Missing SCH segment |
| DQ202 | Missing appointment identifiers |

Rules are intentionally scoped to selected structural and required-field checks. Passing this gate does not guarantee clinical correctness, semantic accuracy, terminology validation, or full standards conformance.

### Observability and reliability

- Structured quality events with acceptance/rejection status, issue codes and fields, validation latency, source, run ID and control ID. No raw HL7 payload is stored in the quality event table by the event recorder.
- Read-only Streamlit dashboard: validation counts, acceptance rates, latency, profile breakdowns, rejection reasons, threshold alerts, and correlated message traces.
- Deterministic synthetic workloads with configurable volume, defect injection and seed; optional batch persistence in a single PostgreSQL transaction.
- Threshold monitoring for rejection rate and P95 validation duration; one-shot or polling mode, with local JSONL history. Thresholds are illustrative, not clinical or production SLAs.
- ADT recovery state, PostgreSQL advisory locking, conditional FHIR creation, resource-mapping verification and retry/recovery logic.
- Java-based FHIR structural validation and Docker support for the Python application.

## Technology stack

Python · HL7 v2 · FHIR R4 (4.0.1) · Firely · PostgreSQL · Psycopg · Streamlit · pandas · pytest · Java / HL7 FHIR Validator CLI · Docker · Git

## Repository layout

```text
hl7/
  samples/
    adt_a01.hl7
    oru_r01.hl7
    siu_s12.hl7
src/
  clinical_data_quality.py
  validation_profiles.py
  quality_gate.py
  quality_event_store.py
  unified_adt_pipeline.py
  transform_adt.py
  transform_oru.py
  transform_siu.py
  transform_diagnostic_report.py
  sync_oru_pipeline.py
  sync_siu_pipeline.py
  fhir_client.py
  ingestion_tracker.py
  conditional_fhir.py
  resource_mapping.py
  retry_control.py
tests/
db/
  migrations/
    001_data_quality_events.sql
tools/                        # Local validator JAR
output/                       # Generated files; Git-ignored
carebridge_dashboard.py
carebridge_quality_monitor.py
synthetic_quality_workload.py
Dockerfile
requirements.txt
README.md
```

## 1. Local setup

Python 3.14.10, PostgreSQL 19 and Java 21 were used in local development. PostgreSQL, Java and a Firely endpoint are only required for the appropriate integration workflows.

```bash
git clone https://github.com/vamseekaturi/healthcare-fhir-interoperability-platform.git
cd healthcare-fhir-interoperability-platform
```

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install streamlit pandas pytest
```

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install streamlit pandas pytest
```

Use the approved PostgreSQL client library on environments where security policy prohibits the bundled binary driver. Do not disable application-control policy.

## 2. Generate resources and run tests

Run from the repository root. First review the checked-in HL7 samples and use only fictitious patient identifiers and demographics. Generate the local fixture resources before running the resource checks.

```bash
python src/transform_adt.py
python src/transform_oru.py
python src/transform_diagnostic_report.py
python src/transform_siu.py
python -m pytest tests -v
```

The local test suite currently covers required-field rules, multiple message profiles, gate behavior, correlation, synthetic ADT generation, basic FHIR resource relationships and quality-monitor behavior. The last reported run passed 43 tests. This suite does not replace integration or clinical conformance testing.

## 3. Run the synthetic quality benchmark (no database or FHIR writes)

```bash
python synthetic_quality_workload.py --count 10000 --invalid-rate 0.20 --seed 42 --run-id workload-benchmark-001
```

The benchmark validates synthetic fixtures and compares outcomes against the injected defects.

| Profile | Accepted | Rejected | Attempts |
| --- | ---: | ---: | ---: |
| ADT^A01 | 2,694 | 640 | 3,334 |
| ORU^R01 | 2,681 | 652 | 3,333 |
| SIU^S12 | 2,625 | 708 | 3,333 |
| **Total** | **8,000** | **2,000** | **10,000** |

## 4. PostgreSQL integration

Use an isolated local database named `healthcare_interop`. An existing application schema is required for integration: `hl7_messages`, `fhir_resource_mappings` and `pipeline_audit_logs`. The quality-event migration under `db/migrations/` is separate from that base schema. Review and execute the migration using a database owner account before using persistence, the monitor or the dashboard. The application role needs the minimum permissions required for the chosen workflow; the dashboard/monitor use read-only transactions, and quality event persistence requires insert permission.

The connection helper reads:

| Environment variable | Local example |
| --- | --- |
| PGHOST | localhost |
| PGPORT | 5432 |
| PGDATABASE | healthcare_interop |
| PGUSER | healthcare_app |
| PGPASSWORD | Set privately at runtime |

For PowerShell, configure the session before starting Python:

```powershell
$env:PGHOST = "localhost"
$env:PGPORT = "5432"
$env:PGDATABASE = "healthcare_interop"
$env:PGUSER = "healthcare_app"
$dbPassword = Read-Host "PostgreSQL application password" -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new("", $dbPassword).Password
Remove-Variable dbPassword
python -c "from src.ingestion_tracker import connect_db; conn = connect_db(); print('PostgreSQL connection: PASS'); conn.close()"
```

No credentials should be stored in tracked files. The base database schema and Firely server are not provisioned automatically by these instructions.

Persist the synthetic benchmark only after the migration and permissions are in place. Use a new run ID if that run already exists:

```bash
python synthetic_quality_workload.py --count 10000 --invalid-rate 0.20 --seed 42 --run-id workload-benchmark-001 --persist
```

The generator writes quality events only, in batches of 500 within one transaction. It does not deliver FHIR resources. Existing persisted run IDs are rejected to prevent accidental duplicate workload insertion.

## 5. Dashboard and quality alerts

Start the dashboard from a shell with the PostgreSQL environment configured:

```bash
python -m streamlit run carebridge_dashboard.py --server.address 127.0.0.1 --server.port 8501
```

Open http://127.0.0.1:8501. To isolate the benchmark, select source `SYNTHETIC_WORKLOAD_TEST`, all profiles, all history, and exact run ID `workload-benchmark-001`.

In a separate configured terminal, evaluate the same run:

```bash
python carebridge_quality_monitor.py --run-id workload-benchmark-001 --max-rejection-pct 10 --max-p95-ms 0.010
```

Expected behavior for the measured benchmark:

- Rejection rate: 20% — exceeds the illustrative 10% threshold.
- P95 validator duration: 0.006 ms — below the illustrative 0.010 ms threshold in that run.
- A breach event is recorded in `output/quality_alerts.jsonl`.

Use the **Quality alerts** tab to inspect the recorded event. To trace a real synthetic ADT synchronization, select its corresponding pipeline source and run ID in **Message trace**. Validation-only workload events intentionally have no FHIR delivery mappings.

For periodic evaluation, add `--watch-seconds 10`. Stop with Ctrl+C. The monitor writes local alert transitions and suppresses repeated identical states within the current process; it does not send external notifications.

## 6. FHIR validation and ADT synchronization

Obtain the official HL7 FHIR Validator CLI from the [HL7 documentation](https://confluence.hl7.org/display/FHIR/Using+the+FHIR+Validator) and save it under `tools/validator_cli.jar`. The JAR is intentionally excluded from Git.

```bash
java -version
java -jar tools/validator_cli.jar output/patient.json -version 4.0.1 -tx n/a
```

The optional `-tx n/a` disables terminology-server verification; structural checks do not establish full semantic/terminology conformance.

Dry-run the resumable ADT pipeline:

```bash
python src/unified_adt_pipeline.py --run-id=adt-demo-001
```

This generates local files and validates Patient and Encounter without PostgreSQL or Firely writes.

For integration, first verify the configured Firely endpoint, database schema and permissions, synthetic fixtures, and isolated local state. Only then run:

```bash
python src/unified_adt_pipeline.py --execute --run-id=adt-demo-001
```

This mode can create records in PostgreSQL and resources on the FHIR server. The pipeline correlates quality events and ingestion mappings using identifiers. A completed named run exits without creating new resources on sequential rerun. Interrupted runs can be resumed with the same ID and `--execute --resume` where supported by the recovery state.

## 7. Docker (optional)

With the local validator JAR and Dockerfile available:

```bash
docker build -t healthcare-fhir:local .
docker volume create healthcare-fhir-output-dev
docker run --rm -v healthcare-fhir-output-dev:/app/output healthcare-fhir:local python3 src/transform_adt.py
docker run --rm -v healthcare-fhir-output-dev:/app/output healthcare-fhir:local python3 src/transform_oru.py
```

These commands demonstrate local transformation and persistent generated files. The current Dockerfile is not a fully provisioned PostgreSQL/Firely/dashboard stack.

## Additional demonstrated integration results

Earlier local tests exercised Appointment generation with three participants, DiagnosticReport with two Observation references, Firely resource synchronization, Docker output persistence, and selected recovery scenarios. The tested Patient, Encounter, Appointment and DiagnosticReport resources passed FHIR structural validation; the tested Observations produced terminology-related warnings with terminology verification disabled.

## Limitations and roadmap

- Integrate the same quality gate into the existing ORU and SIU synchronization pipelines.
- Make clean-database provisioning reproducible, expand integration tests and add CI.
- Add broader malformed-message, semantic, terminology, multi-defect and recovery test cases.
- Benchmark full end-to-end FHIR delivery separately from in-memory validation; record repeatable measurements and system specifications.
- Add production-grade authentication, authorization, auditing and secret management; investigate SMART on FHIR / OAuth 2.0.
- Explore isolated Docker integration orchestration, AWS deployment and Snowflake analytics.

## Data and security

Use only synthetic data and approved local/test services. Do not submit real patient data to public FHIR servers, publish database credentials or expose the local dashboard publicly. Review fixtures, Git history, screenshots and generated data before publication. The project has not been certified for HIPAA compliance, production security or clinical use.

## Author

**Vamsee Krishna Katuri** — [GitHub](https://github.com/vamseekaturi)
