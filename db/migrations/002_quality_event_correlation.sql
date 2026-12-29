BEGIN;

ALTER TABLE public.data_quality_events
ADD COLUMN IF NOT EXISTS hl7_control_id TEXT;

ALTER TABLE public.data_quality_events
ADD COLUMN IF NOT EXISTS run_id TEXT;

CREATE INDEX IF NOT EXISTS idx_dq_events_correlation
ON public.data_quality_events (
    source_system,
    hl7_control_id,
    run_id
);

CREATE INDEX IF NOT EXISTS idx_dq_source_run
ON public.data_quality_events (
    source_system,
    run_id
);

COMMIT;