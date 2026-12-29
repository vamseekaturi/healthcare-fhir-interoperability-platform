"""CareBridge local synthetic-data quality monitor.

Reads PostgreSQL validation metadata only. Alerts are demo policy assessments,
not clinical incident alerts. A one-shot assessment or polling loop writes
state transitions to output/quality_alerts.jsonl; no email, network delivery,
FHIR calls, or database writes are performed.
"""

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from math import isfinite
from pathlib import Path
import re
import sys
from time import sleep
from uuid import uuid4


SYNTHETIC_SOURCES = (
    "SYNTHETIC_QUALITY_TEST",
    "SYNTHETIC_GATE_TEST",
    "UNIFIED_SYNTHETIC_PIPELINE",
    "SYNTHETIC_WORKLOAD_TEST",
)
DEFAULT_LOG = Path(__file__).resolve().parent / "output" / "quality_alerts.jsonl"


@dataclass(frozen=True)
class Thresholds:
    max_rejection_pct: float = 10.0
    max_p95_ms: float = 0.010
    min_events: int = 100

    def __post_init__(self):
        if not isfinite(self.max_rejection_pct) or not 0 <= self.max_rejection_pct <= 100:
            raise ValueError("Rejection threshold must be between 0 and 100 percent.")
        if not isfinite(self.max_p95_ms) or self.max_p95_ms < 0:
            raise ValueError("P95 latency threshold must be finite and nonnegative.")
        if self.min_events < 1:
            raise ValueError("Minimum events must be positive.")


@dataclass(frozen=True)
class RuleResult:
    name: str
    status: str
    observed: float | None
    threshold: float
    unit: str


@dataclass(frozen=True)
class Assessment:
    total: int
    rejected: int
    timed: int
    status: str
    rules: tuple[RuleResult, ...]

    @property
    def signature(self):
        # Stable per-rule state, not the exact metric values. Prevents repeated
        # alerts when the same breach persists across consecutive polls.
        return self.status, tuple((r.name, r.status) for r in self.rules)


def assess(total, rejected, timed, p95_ms, thresholds=Thresholds()):
    if not (0 <= rejected <= total and 0 <= timed <= total):
        raise ValueError("Inconsistent aggregate counts.")
    rejection_pct = (100.0 * rejected / total) if total else None
    p95 = float(p95_ms) if p95_ms is not None else None
    if p95 is not None and (not isfinite(p95) or p95 < 0):
        p95 = None

    def check(name, observed, threshold, unit, sample_count):
        if sample_count < thresholds.min_events or observed is None:
            status = "INSUFFICIENT"
        elif observed > threshold:
            status = "BREACH"
        else:
            status = "PASS"
        return RuleResult(name, status, observed, threshold, unit)

    rules = (
        check("Rejection rate", rejection_pct, thresholds.max_rejection_pct, "%", total),
        check("P95 validation latency", p95, thresholds.max_p95_ms, "ms", timed),
    )
    status = (
        "ALERT" if any(r.status == "BREACH" for r in rules)
        else "INSUFFICIENT" if any(r.status == "INSUFFICIENT" for r in rules)
        else "HEALTHY"
    )
    return Assessment(total, rejected, timed, status, rules)


def transition(previous, current):
    """Describe a change; unchanged states do not generate another event."""
    if previous == current.signature:
        return None
    if current.status == "ALERT":
        return "BREACH"
    if current.status == "HEALTHY":
        if previous and previous[0] == "ALERT":
            return "RECOVERED"
        return "HEALTHY"
    return "INSUFFICIENT_DATA"


def read_metrics(source, run_id=None, window_minutes=None):
    if source not in SYNTHETIC_SOURCES:
        raise ValueError("Unrecognized synthetic source.")
    if (run_id is None) == (window_minutes is None):
        raise ValueError("Specify exactly one run ID or rolling window.")

    from src.ingestion_tracker import connect_db

    params = [source]
    clauses = ["source_system = %s"]
    if run_id is not None:
        clauses.append("run_id = %s")
        params.append(run_id)
    else:
        if not 1 <= window_minutes <= 1440:
            raise ValueError("Window must be 1–1440 minutes.")
        clauses.append("validated_at >= CURRENT_TIMESTAMP - (%s * INTERVAL '1 minute')")
        params.append(window_minutes)
    where = " AND ".join(clauses)
    with connect_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '10s'")
            cur.execute(f"""
                SELECT COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE validation_status = 'REJECTED') AS rejected,
                       COUNT(validation_duration_ms) AS timed,
                       percentile_cont(0.95) WITHIN GROUP (
                           ORDER BY validation_duration_ms
                       ) AS p95_ms
                FROM public.data_quality_events
                WHERE {where}
            """, tuple(params))
            return cur.fetchone()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_transition(log_path, event_type, scope, thresholds, assessment=None, error_class=None):
    event = {
        "event_id": str(uuid4()),
        "observed_at_utc": utc_now(),
        "environment": "SYNTHETIC_DEMO",
        "event_type": event_type,
        "scope": scope,
        "thresholds": asdict(thresholds),
        "assessment": asdict(assessment) if assessment else None,
        "error_class": error_class,
    }
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(event, allow_nan=False) + "\n")
    return event


def fmt(value, unit):
    if value is None:
        return "N/A"
    return f"{value:.2f}%" if unit == "%" else f"{value:.3f} ms"


def print_assessment(assessment, thresholds):
    print(f"[{utc_now()}] {assessment.status} · {assessment.total:,} validation events")
    print(f"  Rejected: {assessment.rejected:,} · timed: {assessment.timed:,}")
    for rule in assessment.rules:
        print(f"  {rule.status:12} {rule.name}: {fmt(rule.observed, rule.unit)} "
              f"(limit {fmt(rule.threshold, rule.unit)})")
    if assessment.status == "INSUFFICIENT":
        print(f"  At least {thresholds.min_events:,} applicable events are required per rule.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=SYNTHETIC_SOURCES, default="SYNTHETIC_WORKLOAD_TEST")
    scope_group = parser.add_mutually_exclusive_group()
    scope_group.add_argument("--run-id", help="Exact synthetic run ID")
    scope_group.add_argument("--window-minutes", type=int, help="Rolling window; default 60")
    parser.add_argument("--max-rejection-pct", type=float, default=10.0)
    parser.add_argument("--max-p95-ms", type=float, default=0.010)
    parser.add_argument("--min-events", type=int, default=100)
    parser.add_argument("--watch-seconds", type=int, default=0, help="Polling interval; 0 evaluates once")
    parser.add_argument("--fail-on-alert", action="store_true", help="One-shot evaluation returns exit code 2 on ALERT")
    args = parser.parse_args(argv)

    try:
        thresholds = Thresholds(args.max_rejection_pct, args.max_p95_ms, args.min_events)
    except ValueError as error:
        parser.error(str(error))
    if args.run_id is not None and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", args.run_id):
        parser.error("Invalid run ID.")
    window = None if args.run_id is not None else (args.window_minutes if args.window_minutes is not None else 60)
    if window is not None and not 1 <= window <= 1440:
        parser.error("--window-minutes must be 1–1440.")
    if args.watch_seconds != 0 and args.watch_seconds < 5:
        parser.error("--watch-seconds must be 0 or at least 5.")
    if args.watch_seconds and args.fail_on_alert:
        parser.error("--fail-on-alert is supported only for one-shot assessment.")

    scope = {"source_system": args.source, "run_id": args.run_id, "window_minutes": window}
    print("CareBridge quality monitor — SYNTHETIC DEMO ONLY")
    print("Scope:", args.run_id or f"last {window} minutes")
    print("Source:", args.source)
    print("Local event log:", DEFAULT_LOG)
    print("Thresholds are illustrative, not clinical or production SLAs.\n")
    previous = None
    while True:
        try:
            metrics = read_metrics(args.source, args.run_id, window)
            assessment = assess(*metrics, thresholds)
        except Exception as exc:
            signature = ("MONITOR_ERROR", type(exc).__name__)
            if previous != signature:
                print(f"[{utc_now()}] MONITOR_ERROR: {type(exc).__name__}", file=sys.stderr)
                record_transition(DEFAULT_LOG, "MONITOR_ERROR", scope, thresholds,
                                  error_class=type(exc).__name__)
            previous = signature
            if not args.watch_seconds:
                return 1
        else:
            event_type = transition(previous, assessment)
            if event_type:
                print_assessment(assessment, thresholds)
                record_transition(DEFAULT_LOG, event_type, scope, thresholds, assessment)
                print("  Local event recorded:", event_type)
            else:
                print(f"[{utc_now()}] {assessment.status} · no state change")
            previous = assessment.signature
            if not args.watch_seconds:
                return 2 if assessment.status == "ALERT" and args.fail_on_alert else 0
        sleep(args.watch_seconds)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nMonitor stopped.")
        sys.exit(0)
