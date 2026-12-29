"""Generate and validate synthetic HL7 messages; optionally persist quality events.

Place in the fhir-healthcare-platform project root.
Dry run (default): python synthetic_quality_workload.py --count 300
Persist: python synthetic_quality_workload.py --count 300 --run-id workload-smoke-001 --persist

The validator is the actual src.clinical_data_quality.validate_message.
No Firely API calls, real patient records, or hl7_messages ingestion writes.
"""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from math import isfinite
import random
import re
from statistics import mean
import sys
from time import perf_counter_ns
from uuid import uuid4


SOURCE = "SYNTHETIC_WORKLOAD_TEST"
PROFILES = ("ADT^A01", "ORU^R01", "SIU^S12")
DEFECTS = {
    "ADT^A01": {
        "missing_control_id": "DQ004",
        "missing_pid": "DQ005",
        "missing_patient_id": "DQ006",
    },
    "ORU^R01": {
        "missing_control_id": "DQ004",
        "missing_obr": "DQ101",
        "missing_obx": "DQ102",
        "missing_second_obx_code": "DQ103",
        "missing_pid": "DQ005",
    },
    "SIU^S12": {
        "missing_control_id": "DQ004",
        "missing_sch": "DQ201",
        "missing_appointment_ids": "DQ202",
        "missing_patient_id": "DQ006",
    },
}
BATCH_SIZE = 500
INSERT_EVENT = """
    INSERT INTO public.data_quality_events (
        event_id, source_system, expected_message_type,
        validation_status, issues, validation_duration_ms,
        hl7_control_id, run_id
    )
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
"""


class WorkloadError(RuntimeError):
    pass


@dataclass(frozen=True)
class Case:
    profile: str
    control_id: str | None
    message: str
    defect: str | None
    expected_code: str | None


@dataclass(frozen=True)
class MeasuredEvent:
    case: Case
    is_valid: bool
    issues: tuple
    duration_ms: float


def make_case(profile, token, defect=None):
    if profile not in PROFILES or (defect is not None and defect not in DEFECTS[profile]):
        raise ValueError("Unsupported synthetic scenario")
    sender = {"ADT^A01": "DEMO_EHR", "ORU^R01": "LAB", "SIU^S12": "SCHEDULER"}[profile]
    control_id = "WL-" + token
    msh = [
        "MSH", r"^~\&", sender, "HOSPITAL", "FHIR", "FACILITY",
        "20261221120000", "", profile, control_id, "P", "2.5.1"
    ]
    pid = ["PID", "1", "", "SYN-" + token + "^^^DEMO^MR", "", "DEMO^PATIENT"]
    segments = [msh]

    if profile == "SIU^S12":
        segments.append(["SCH", "APT-" + token, "FILL-" + token])
    segments.append(pid)
    if profile == "ORU^R01":
        segments.extend([
            ["OBR", "1", "", "ORDER-" + token, "LAB001^Lab Panel"],
            ["OBX", "1", "NM", "2345-7^Glucose^LN", "", "95", "mg/dL"],
            ["OBX", "2", "NM", "718-7^Hemoglobin^LN", "", "13", "g/dL"],
        ])

    if defect == "missing_control_id":
        msh[9] = ""
        control_id = None
    elif defect == "missing_patient_id":
        pid[3] = ""
    elif defect in ("missing_pid", "missing_obr", "missing_obx", "missing_sch"):
        remove = {
            "missing_pid": "PID", "missing_obr": "OBR",
            "missing_obx": "OBX", "missing_sch": "SCH"
        }[defect]
        segments = [segment for segment in segments if segment[0] != remove]
    elif defect == "missing_second_obx_code":
        next(segment for segment in segments if segment[:2] == ["OBX", "2"])[3] = ""
    elif defect == "missing_appointment_ids":
        sch = next(segment for segment in segments if segment[0] == "SCH")
        sch[1] = sch[2] = ""

    message = "\r".join("|".join(segment) for segment in segments) + "\r"
    return Case(
        profile=profile, control_id=control_id, message=message, defect=defect,
        expected_code=DEFECTS[profile][defect] if defect else None,
    )


def generate_cases(count, invalid_count, seed, run_id):
    rng = random.Random(seed)
    # Evenly allocate message profiles and randomly distribute exactly the
    # requested number of defective messages.
    profiles = [PROFILES[i % len(PROFILES)] for i in range(count)]
    rng.shuffle(profiles)
    invalid_positions = set(rng.sample(range(count), invalid_count))
    run_token = sha256(run_id.encode("utf-8")).hexdigest()[:16]

    for position, profile in enumerate(profiles):
        defect = (
            rng.choice(tuple(DEFECTS[profile]))
            if position in invalid_positions else None
        )
        yield make_case(profile, f"{run_token}-{position + 1:06d}", defect)


def matches_expected(event):
    if event.case.expected_code is None:
        return event.is_valid
    return (
        not event.is_valid
        and event.case.expected_code in {code for code, _ in event.issues}
    )


def measure(case, validator):
    start = perf_counter_ns()
    result = validator(case.message)
    duration_ms = (perf_counter_ns() - start) / 1_000_000
    return MeasuredEvent(
        case=case, is_valid=result.is_valid,
        issues=tuple((issue.code, issue.field) for issue in result.issues),
        duration_ms=duration_ms,
    )


def preflight(validator):
    # The fixtures are checked against the project's real profiles before any
    # benchmark is run. These checks are intentionally not persisted or timed
    # as part of the workload.
    for profile in PROFILES:
        for index, defect in enumerate((None, *DEFECTS[profile])):
            case = make_case(profile, f"PREFLIGHT-{index:02d}", defect)
            result = measure(case, validator)
            if not matches_expected(result):
                raise WorkloadError(
                    f"Fixture preflight failed for {profile}, "
                    f"{defect or 'valid'}: expected {case.expected_code or 'ACCEPTED'}, "
                    f"observed {[code for code, _ in result.issues]}"
                )
    print("Validation fixture preflight: PASS")


def percentile(values, fraction):
    ordered = sorted(values)
    index = (len(ordered) - 1) * fraction
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def summarize(events, elapsed_seconds):
    counts = defaultdict(Counter)
    defects = Counter()
    issue_counts = Counter()
    mismatches = []
    false_accept = false_reject = 0
    expected_invalid = 0
    detected_invalid = 0

    for event in events:
        case = event.case
        status = "ACCEPTED" if event.is_valid else "REJECTED"
        counts[case.profile][status] += 1
        if case.defect:
            expected_invalid += 1
            defects[(case.profile, case.defect)] += 1
            if not event.is_valid:
                detected_invalid += 1
            else:
                false_accept += 1
        elif not event.is_valid:
            false_reject += 1
        if not matches_expected(event):
            mismatches.append((case.profile, case.defect, case.expected_code,
                               tuple(code for code, _ in event.issues)))
        issue_counts.update(code for code, _ in event.issues)

    total = len(events)
    accepted = sum(event.is_valid for event in events)
    durations = [event.duration_ms for event in events]
    matching = total - len(mismatches)

    print("\nValidation benchmark")
    print("-" * 50)
    print(f"Total validation attempts:      {total:,}")
    print(f"Expected defects:               {expected_invalid:,}")
    print(f"Accepted:                       {accepted:,}")
    print(f"Rejected:                       {total - accepted:,}")
    print(f"Acceptance rate:                {100 * accepted / total:.2f}%")
    print(f"Defect detection rate:          {100 * detected_invalid / expected_invalid:.2f}%" if expected_invalid else "Defect detection rate:          N/A (no defects)")
    print(f"Expected rule/outcome matches:  {matching:,}/{total:,} ({100 * matching / total:.2f}%)")
    print(f"False accepts / false rejects:  {false_accept:,} / {false_reject:,}")
    print(f"Mean validator duration:        {mean(durations):.3f} ms")
    print(f"P50 / P95 / P99:               {percentile(durations, .50):.3f} / {percentile(durations, .95):.3f} / {percentile(durations, .99):.3f} ms")
    print(f"Validation loop wall time:      {elapsed_seconds:.3f} s")
    print(f"Validation loop throughput:     {total / elapsed_seconds:,.1f} attempts/s")
    print("Timings exclude fixture generation, PostgreSQL writes and FHIR delivery.\n")

    print(f"{'HL7 profile':<12}{'Accepted':>12}{'Rejected':>12}{'Total':>12}")
    for profile in PROFILES:
        row = counts[profile]
        print(f"{profile:<12}{row['ACCEPTED']:>12,}{row['REJECTED']:>12,}{sum(row.values()):>12,}")

    print("\nInjected defects:")
    for (profile, defect), count in sorted(defects.items()):
        print(f"  {profile} {defect}: {count:,}")
    print("\nObserved issue codes:")
    for code, count in issue_counts.most_common():
        print(f"  {code}: {count:,}")

    if mismatches:
        for mismatch in mismatches[:5]:
            print("Unexpected result:", mismatch)
        raise WorkloadError(
            f"{len(mismatches):,} unexpected validation results; "
            "no benchmark events were persisted."
        )


def persist_events(events, run_id):
    # Deliberately reuse the current app's existing credential configuration.
    # One connection + one atomic transaction, instead of one connection per
    # event. Values follow the same schema as record_quality_event().
    from psycopg.types.json import Jsonb
    from src.ingestion_tracker import connect_db

    lock_key = int.from_bytes(
        sha256(f"{SOURCE}:{run_id}".encode()).digest()[:8], "big", signed=True
    )

    with connect_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            if cur.fetchone()[0] != "healthcare_interop":
                raise WorkloadError("Unexpected database; expected healthcare_interop")

            cur.execute("SELECT pg_try_advisory_xact_lock(%s)", (lock_key,))
            if not cur.fetchone()[0]:
                raise WorkloadError("Another workload writer owns this run ID")

            cur.execute("""
                SELECT COUNT(*) FROM public.data_quality_events
                WHERE source_system = %s AND run_id = %s
            """, (SOURCE, run_id))
            if cur.fetchone()[0] != 0:
                raise WorkloadError(
                    "This workload run ID already exists; choose a new run ID."
                )

            for offset in range(0, len(events), BATCH_SIZE):
                batch = events[offset:offset + BATCH_SIZE]
                params = [
                    (
                        uuid4(), SOURCE, event.case.profile,
                        "ACCEPTED" if event.is_valid else "REJECTED",
                        Jsonb([{"code": code, "field": field} for code, field in event.issues]),
                        round(event.duration_ms, 3),
                        event.case.control_id, run_id,
                    )
                    for event in batch
                ]
                cur.executemany(INSERT_EVENT, params)
                print(f"Staged {offset + len(batch):,}/{len(events):,} events")

    print(f"PostgreSQL transaction committed: {len(events):,} validation events")


def run_id_default():
    return "workload-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=300, help="Number of validation attempts")
    parser.add_argument("--invalid-rate", type=float, default=0.20, help="Fraction of injected defects (0.0 to 1.0)")
    parser.add_argument("--seed", type=int, default=42, help="Reproducible profile/defect distribution")
    parser.add_argument("--run-id", default=None, help="Unique workload identifier")
    parser.add_argument("--persist", action="store_true", help="Commit measured validation events to local PostgreSQL")
    args = parser.parse_args(argv)

    if not 1 <= args.count <= 50_000:
        parser.error("--count must be between 1 and 50000")
    if not isfinite(args.invalid_rate) or not 0 <= args.invalid_rate <= 1:
        parser.error("--invalid-rate must be between 0 and 1")
    run_id = args.run_id if args.run_id is not None else run_id_default()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", run_id):
        parser.error("--run-id must be 1–64 lowercase letters, digits, hyphens or underscores")
    invalid_count = int(args.count * args.invalid_rate + .5)

    from src.clinical_data_quality import validate_message

    print("CareBridge synthetic validation workload")
    print("Mode:", "PERSIST" if args.persist else "DRY RUN")
    print("Run ID:", run_id)
    print(f"Requested workload: {args.count:,} messages, {invalid_count:,} injected defects")
    preflight(validate_message)

    cases = list(generate_cases(args.count, invalid_count, args.seed, run_id))
    start = perf_counter_ns()
    events = [measure(case, validate_message) for case in cases]
    validation_seconds = max((perf_counter_ns() - start) / 1_000_000_000, 1e-9)
    summarize(events, validation_seconds)

    if args.persist:
        start = perf_counter_ns()
        persist_events(events, run_id)
        write_seconds = (perf_counter_ns() - start) / 1_000_000_000
        print(f"PostgreSQL persistence wall time: {write_seconds:.3f} s")
    else:
        print("DRY RUN: No PostgreSQL writes performed.")
    print("No Firely requests or ingestion tracking writes performed.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except WorkloadError as error:
        print(f"WORKLOAD STOPPED: {error}", file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        print(
            f"WORKLOAD FAILED: {type(error).__name__}. "
            "Check dependencies, database configuration and permissions. "
            "If a commit was attempted, verify this run ID before retrying.",
            file=sys.stderr,
        )
        sys.exit(1)
