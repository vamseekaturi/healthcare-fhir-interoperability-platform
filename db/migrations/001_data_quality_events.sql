CREATE TABLE IF NOT EXISTS public.data_quality_events (

    event_id UUID PRIMARY KEY,

    source_system TEXT NOT NULL,

    expected_message_type TEXT NOT NULL,

    validation_status TEXT NOT NULL
        CHECK (
            validation_status IN ('ACCEPTED', 'REJECTED')
        ),

    issues JSONB NOT NULL DEFAULT '[]'::jsonb,

    validation_duration_ms NUMERIC(12, 3) NOT NULL
        CHECK (validation_duration_ms >= 0),

    validated_at TIMESTAMPTZ NOT NULL
        DEFAULT CURRENT_TIMESTAMP,

    CHECK (jsonb_typeof(issues) = 'array'),

    CHECK (
        (
            validation_status = 'ACCEPTED'
            AND jsonb_array_length(issues) = 0
        )
        OR
        (
            validation_status = 'REJECTED'
            AND jsonb_array_length(issues) > 0
        )
    )
);

CREATE INDEX IF NOT EXISTS idx_dq_validated_at
ON public.data_quality_events(validated_at);

CREATE INDEX IF NOT EXISTS idx_dq_status_type
ON public.data_quality_events(
    validation_status,
    expected_message_type
);