
def record_mapping(
    cursor,
    message_id,
    resource_type,
    resource_id,
    source_identifier=None
):
    if not resource_type or not resource_id:
        raise ValueError(
            "Resource type and ID are required"
        )

    cursor.execute("""
        INSERT INTO fhir_resource_mappings (
            message_id,
            resource_type,
            source_identifier,
            fhir_resource_id,
            fhir_server_url
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (
            message_id,
            resource_type,
            fhir_resource_id
        )
        DO NOTHING
        RETURNING mapping_id
    """, (
        message_id,
        resource_type,
        source_identifier,
        resource_id,
        "https://server.fire.ly/r4"
    ))

    row = cursor.fetchone()

    if row:
        mapping_id = row[0]

        cursor.execute("""
            INSERT INTO pipeline_audit_logs (
                message_id,
                event_type,
                event_status,
                details
            )
            VALUES (
                %s,
                'FHIR_RESOURCE_MAPPED',
                'SUCCESS',
                %s
            )
        """, (
            message_id,
            f"{resource_type} resource mapping recorded"
        ))

        return mapping_id

    cursor.execute("""
        SELECT mapping_id
        FROM fhir_resource_mappings
        WHERE message_id = %s
          AND resource_type = %s
          AND fhir_resource_id = %s
    """, (
        message_id,
        resource_type,
        resource_id
    ))

    existing = cursor.fetchone()

    if existing is None:
        raise RuntimeError("Mapping lookup failed")

    return existing[0]
