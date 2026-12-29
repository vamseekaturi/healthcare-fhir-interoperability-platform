"""CareBridge: local, read-only clinical data quality observability dashboard.
No raw HL7 payloads, clinical values, or FHIR server requests are used.
"""

from contextlib import contextmanager
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from carebridge_quality_monitor import SYNTHETIC_SOURCES, Thresholds, assess
PROFILES = ("ADT^A01", "ORU^R01", "SIU^S12")
COLORS = ["#159C85", "#DC6673"]
MAX_RECENT = 200
RULE_LABELS = {
    "DQ001": "Missing or malformed MSH",
    "DQ002": "Unsupported encoding",
    "DQ003": "Unsupported message type",
    "DQ004": "Missing control ID",
    "DQ005": "Missing PID",
    "DQ006": "Missing patient ID",
    "DQ101": "Missing OBR",
    "DQ102": "Missing OBX",
    "DQ103": "Missing OBX code",
    "DQ201": "Missing SCH",
    "DQ202": "Missing appointment IDs",
}


@contextmanager
def read_connection():
    # Import inside the connection handler so driver errors receive safe UI feedback.
    from src.ingestion_tracker import connect_db

    with connect_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
            )
            cur.execute("SET LOCAL statement_timeout = '10s'")
        yield conn


def filter_clause(source, profile, days, run_id=""):
    """Only trusted SQL fragments are composed; user values are bound."""
    if source != "All sources" and source not in SYNTHETIC_SOURCES:
        raise ValueError("Unrecognized synthetic source")
    if profile != "All profiles" and profile not in PROFILES:
        raise ValueError("Unrecognized HL7 profile")
    if days not in (None, 1, 7, 30):
        raise ValueError("Unsupported time window")

    clauses = ["q.source_system = ANY(%s)"]
    params = [list(SYNTHETIC_SOURCES)]

    if source != "All sources":
        clauses.append("q.source_system = %s")
        params.append(source)
    if profile != "All profiles":
        clauses.append("q.expected_message_type = %s")
        params.append(profile)
    if days is not None:
        clauses.append("q.validated_at >= CURRENT_TIMESTAMP - (%s * INTERVAL '1 day')")
        params.append(days)

    if run_id:
        clauses.append("q.run_id = %s")
        params.append(run_id)

    return " AND ".join(clauses), tuple(params)


def fetch(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        columns = [column.name for column in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def load_dashboard(source, profile, days, run_id=""):
    where, params = filter_clause(source, profile, days, run_id)
    with read_connection() as conn:
        summary = fetch(conn, f"""
            SELECT COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE q.validation_status = 'ACCEPTED') AS accepted,
                   COUNT(*) FILTER (WHERE q.validation_status = 'REJECTED') AS rejected,
                   COUNT(q.validation_duration_ms) AS timed,
                   AVG(q.validation_duration_ms) AS average_ms,
                   percentile_cont(0.95) WITHIN GROUP (
                       ORDER BY q.validation_duration_ms
                   ) AS p95_ms
            FROM public.data_quality_events q
            WHERE {where}
        """, params)[0]

        profiles = fetch(conn, f"""
            SELECT q.expected_message_type AS profile,
                   COUNT(*) FILTER (WHERE q.validation_status = 'ACCEPTED') AS "Accepted",
                   COUNT(*) FILTER (WHERE q.validation_status = 'REJECTED') AS "Rejected"
            FROM public.data_quality_events q
            WHERE {where}
            GROUP BY q.expected_message_type
            ORDER BY q.expected_message_type
        """, params)

        trend = fetch(conn, f"""
            SELECT (q.validated_at AT TIME ZONE 'UTC')::date AS day,
                   COUNT(*) FILTER (WHERE q.validation_status = 'ACCEPTED') AS "Accepted",
                   COUNT(*) FILTER (WHERE q.validation_status = 'REJECTED') AS "Rejected"
            FROM public.data_quality_events q
            WHERE {where}
            GROUP BY 1
            ORDER BY 1
        """, params)

        issues = fetch(conn, f"""
            SELECT COALESCE(issue.value ->> 'code', 'UNKNOWN') AS code,
                   COALESCE(issue.value ->> 'field', 'UNKNOWN') AS field,
                   COUNT(*) AS occurrences,
                   COUNT(DISTINCT q.event_id) AS affected_events
            FROM public.data_quality_events q
            CROSS JOIN LATERAL jsonb_array_elements(
                CASE WHEN jsonb_typeof(q.issues) = 'array'
                     THEN q.issues ELSE '[]'::jsonb END
            ) AS issue(value)
            WHERE {where}
              AND q.validation_status = 'REJECTED'
            GROUP BY 1, 2
            ORDER BY occurrences DESC, code, field
        """, params)

        # Distinct ingested messages: each retry can create another validation
        # event, and each message can map to several FHIR resources.
        processing = fetch(conn, f"""
            WITH matched AS (
                SELECT DISTINCT m.message_id, m.processing_status
                FROM public.data_quality_events q
                JOIN public.hl7_messages m
                  ON q.source_system = m.source_system
                 AND q.hl7_control_id = m.hl7_control_id
                WHERE {where}
            )
            SELECT COUNT(*) AS matched,
                   COUNT(*) FILTER (WHERE processing_status = 'COMPLETED') AS completed,
                   COUNT(*) FILTER (WHERE processing_status = 'FAILED') AS failed,
                   COUNT(*) FILTER (
                       WHERE processing_status IN ('RECEIVED', 'PROCESSING')
                   ) AS pending,
                   (SELECT COUNT(*)
                    FROM public.fhir_resource_mappings r
                    JOIN matched m ON r.message_id = m.message_id) AS mappings
            FROM matched
        """, params)[0]

        recent = fetch(conn, f"""
            SELECT q.event_id::text AS event_id,
                   q.validated_at AT TIME ZONE 'UTC' AS validated_at_utc,
                   q.source_system,
                   q.expected_message_type AS profile,
                   q.validation_status AS validation,
                   q.validation_duration_ms AS duration_ms,
                   q.run_id,
                   q.hl7_control_id,
                   CASE WHEN jsonb_typeof(q.issues) = 'array'
                        THEN jsonb_array_length(q.issues) ELSE 0 END AS issue_count,
                   m.message_id,
                   m.processing_status
            FROM public.data_quality_events q
            LEFT JOIN public.hl7_messages m
              ON q.source_system = m.source_system
             AND q.hl7_control_id = m.hl7_control_id
            WHERE {where}
            ORDER BY q.validated_at DESC, q.event_id DESC
            LIMIT %s
        """, (*params, MAX_RECENT))

    return summary, profiles, trend, issues, processing, recent


def load_trace(event_id):
    """Return only the exact selected synthetic event and its resource mappings."""
    with read_connection() as conn:
        return fetch(conn, """
            SELECT q.event_id::text AS event_id,
                   q.run_id, q.hl7_control_id, q.source_system,
                   q.validation_status,
                   m.message_id, m.processing_status,
                   r.resource_type, r.fhir_resource_id
            FROM public.data_quality_events q
            LEFT JOIN public.hl7_messages m
              ON q.source_system = m.source_system
             AND q.hl7_control_id = m.hl7_control_id
            LEFT JOIN public.fhir_resource_mappings r
              ON m.message_id = r.message_id
            WHERE q.event_id = %s::uuid AND q.source_system = ANY(%s)
            ORDER BY r.resource_type, r.fhir_resource_id
        """, (event_id, list(SYNTHETIC_SOURCES)))


def fmt_ms(value):
    return "—" if value is None else f"{float(value):.3f} ms"


def percent(numerator, denominator):
    return "—" if not denominator else f"{100 * numerator / denominator:.1f}%"


def draw_bars(rows, index):
    if not rows:
        st.info("No events match these filters.")
        return
    chart = pd.DataFrame(rows).set_index(index)[["Accepted", "Rejected"]]
    # A date axis with only one day otherwise renders as a nearly invisible
    # continuous-time bar. ISO date categories are sorted chronologically.
    chart.index = chart.index.map(str)
    st.bar_chart(chart, color=COLORS, stack=False)


def main():
    st.set_page_config(
        page_title="CareBridge | Clinical data quality",
        page_icon="✚",
        layout="wide",
    )

    # The app remains usable without CSS or an external stylesheet.
    st.markdown(
        """
        <style>
          [data-testid="stAppViewContainer"] .block-container {
            max-width: 1480px;
            padding-top: 2.4rem;
          }
          [data-testid="stMetric"] {
            border: 1px solid rgba(128,128,128,.23);
            border-radius: 12px;
            padding: 1rem 1.15rem;
          }
          [data-testid="stMetricValue"] {
            font-size: clamp(1.45rem, 3vw, 2rem);
          }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.title("CareBridge")
    st.caption("Clinical data quality & interoperability observability")

    with st.sidebar:
        st.header("Filters")
        days_label = st.selectbox(
            "Validation window",
            ("All history", "Last 24 hours", "Last 7 days", "Last 30 days"),
        )
        days = {
            "All history": None,
            "Last 24 hours": 1,
            "Last 7 days": 7,
            "Last 30 days": 30,
        }[days_label]
        source = st.selectbox("Source", ("All sources", *SYNTHETIC_SOURCES))
        profile = st.selectbox("Expected HL7 profile", ("All profiles", *PROFILES))
        run_id = st.text_input("Run ID (exact match)", placeholder="Leave blank for all runs").strip()
        st.button("Refresh PostgreSQL data", width="stretch")
        st.divider()
        st.caption("Local test environment • known synthetic sources only")
        st.caption("The dashboard performs read-only PostgreSQL transactions.")

    try:
        summary, profiles, trend, issues, processing, recent = load_dashboard(
            source, profile, days, run_id
        )
    except Exception as exc:
        st.error("Unable to read the observability database.")
        st.caption(
            f"Error class: {type(exc).__name__}. "
            "Check PostgreSQL availability, the configured environment variables, "
            "driver permissions, and SELECT access to the three observability tables."
        )
        st.stop()
        return

    st.caption(
        "PostgreSQL connected · snapshot loaded "
        + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    )
    total, accepted, rejected = (
        summary["total"], summary["accepted"], summary["rejected"]
    )
    a, b, c = st.columns(3)
    a.metric("Validation attempts", f"{total:,}")
    b.metric("Accepted", f"{accepted:,}", help="Accepted validation events")
    c.metric("Rejected", f"{rejected:,}", help="Rejected validation events")
    d, e, f = st.columns(3)
    d.metric("Acceptance rate", percent(accepted, total))
    e.metric("Mean validation time", fmt_ms(summary["average_ms"]))
    f.metric("P95 validation time", fmt_ms(summary["p95_ms"]))
    st.caption("Validation attempts include retries; duration excludes FHIR delivery.")
    if source == "SYNTHETIC_WORKLOAD_TEST":
        st.info("Validation-only workload: no Firely resource writes or ingestion tracking.")

    overview, failures, alerts, trace_tab = st.tabs(
        ["Overview", "Quality failures", "Quality alerts", "Message trace"]
    )

    with overview:
        left, right = st.columns(2)
        with left:
            st.subheader("Quality by HL7 profile")
            draw_bars(profiles, "profile")
        with right:
            st.subheader("Validation events by day")
            draw_bars(trend, "day")

        st.subheader("Correlated ingestion and FHIR mappings")
        a, b, c = st.columns(3)
        d, e = st.columns(2)
        for col, label, key in [
            (a, "Matched messages", "matched"),
            (b, "Completed", "completed"),
            (c, "Failed", "failed"),
            (d, "Pending", "pending"),
            (e, "FHIR mappings", "mappings"),
        ]:
            col.metric(label, f"{processing[key]:,}")
        st.caption(
            "Counts are distinct ingested messages and their stored mappings. "
            "Older events without correlation IDs and rejected events without "
            "ingestion records are not counted as matched messages."
        )
        if not total:
            st.info("No validation events match this selection.")

    with failures:
        st.subheader("Rejection reasons")
        if issues:
            issue_frame = pd.DataFrame(issues)
            issue_frame["reason"] = issue_frame["code"].map(RULE_LABELS).fillna("Other issue")
            issue_frame["label"] = issue_frame["code"] + " · " + issue_frame["reason"]
            chart = issue_frame.groupby("label")["occurrences"].sum().sort_values(ascending=False)
            st.bar_chart(chart, color="#DC6673", horizontal=True, sort=False)
            st.dataframe(
                issue_frame.drop(columns=["label"]).rename(columns={
                    "code": "Rule", "field": "HL7 field", "reason": "Reason",
                    "occurrences": "Issue occurrences",
                    "affected_events": "Affected validation events",
                }),
                hide_index=True,
                width="stretch",
            )
            st.caption(
                "A rejected event may have multiple issues; issue occurrences "
                "are not the same as rejected-message counts."
            )
        else:
            st.info("No recorded rejection reasons match these filters.")

    with alerts:
        st.subheader("Quality alert policy")
        st.caption(
            "Synthetic demo only. These configurable limits are illustrative, "
            "not clinical safety standards or production service levels. "
            "The selected source, profile, window and run ID define the assessment."
        )
        a, b, c = st.columns(3)
        max_rejection_pct = a.number_input(
            "Maximum rejection rate (%)", min_value=0.0,
            max_value=100.0, value=10.0, step=1.0,
        )
        max_p95_ms = b.number_input(
            "Maximum P95 validation (ms)", min_value=0.0,
            value=0.010, step=0.001, format="%.3f",
        )
        min_events = c.number_input(
            "Minimum events per rule", min_value=1, value=100, step=10,
        )
        assessment = assess(
            summary["total"], summary["rejected"], summary["timed"],
            summary["p95_ms"],
            Thresholds(float(max_rejection_pct), float(max_p95_ms), int(min_events)),
        )
        if assessment.status == "ALERT":
            st.error("DEMO ALERT — one or more configured limits exceeded.")
        elif assessment.status == "HEALTHY":
            st.success("Within configured demo limits.")
        else:
            st.warning("Insufficient events or latency data to evaluate every rule.")
        rows = []
        for rule in assessment.rules:
            precision = 2 if rule.unit == "%" else 3
            rows.append({
                "Rule": rule.name,
                "Observed": "N/A" if rule.observed is None else f"{rule.observed:.{precision}f} {rule.unit}",
                "Limit": f"{rule.threshold:.{precision}f} {rule.unit}",
                "Assessment": rule.status,
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption(
            "Thresholds breach only when the observed value is greater than the limit. "
            "The P95 rule requires enough recorded durations. This tab evaluates "
            "the current snapshot; the separate monitor CLI logs state transitions."
        )

    with trace_tab:
        st.subheader("Recent validation events")
        st.caption(
            f"Showing up to {MAX_RECENT} events; timestamps are UTC. "
            "Select one event to inspect its associated resource mappings."
        )
        if not recent:
            st.info("No events available for tracing.")
            return

        frame = pd.DataFrame(recent)
        # IDs are strings when displayed, avoiding loss of bigint precision.
        frame["message_id"] = [
            str(row["message_id"]) if row["message_id"] is not None else None
            for row in recent
        ]
        st.dataframe(frame.drop(columns=["event_id"]), hide_index=True,
                     width="stretch")

        choices = {row["event_id"]: row for row in recent}

        def trace_label(event_id):
            row = choices[event_id]
            return (
                f"{row['run_id'] or 'Uncorrelated event'} | "
                f"{row['profile']} | {row['validation']} | {event_id[:8]}"
            )

        event_id = st.selectbox(
            "Select validation event", list(choices), format_func=trace_label
        )
        try:
            trace = load_trace(event_id)
        except Exception as exc:
            st.warning(f"Unable to load the selected trace ({type(exc).__name__}).")
            return

        if not trace:
            st.info("The selected event is no longer available. Refresh the dashboard.")
            return
        event = trace[0]
        c1, c2, c3 = st.columns(3)
        c1.metric("Validation", event["validation_status"])
        c2.metric("Ingestion status", event["processing_status"] or "Not linked")
        c3.metric("Message ID", str(event["message_id"]) if event["message_id"] is not None else "—")
        st.write("Run ID:", event["run_id"] or "Not recorded")
        st.write("HL7 control ID:", event["hl7_control_id"] or "Not recorded")
        mappings = [
            {"Resource type": row["resource_type"], "FHIR resource ID": row["fhir_resource_id"]}
            for row in trace if row["resource_type"] is not None
        ]
        if mappings:
            st.dataframe(pd.DataFrame(mappings), hide_index=True, width="stretch")
            st.caption("Stored resource mappings; this dashboard does not query Firely.")
        else:
            st.info("No FHIR resource mappings are linked to this event.")


if __name__ == "__main__":
    main()
