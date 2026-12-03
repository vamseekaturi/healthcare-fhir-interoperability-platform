
import os
import psycopg


def main():
    password = os.environ.get("PGPASSWORD")

    if not password:
        raise RuntimeError("PGPASSWORD is not configured")

    with psycopg.connect(
        host="localhost",
        port=5432,
        dbname="healthcare_interop",
        user="healthcare_app",
        password=password,
        connect_timeout=10
    ) as conn:

        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT current_database(), current_user"
            )

            database, username = cursor.fetchone()

            print("PostgreSQL connection: PASS")
            print("Database:", database)
            print("User:", username)

            cursor.execute("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                ORDER BY table_name
            """)

            tables = [row[0] for row in cursor.fetchall()]

            print("\nAvailable tables:")

            for table in tables:
                print("-", table)

            expected = {
                "hl7_messages",
                "fhir_resource_mappings",
                "pipeline_audit_logs"
            }

            assert expected.issubset(set(tables)), (
                "Required tables are missing"
            )

            print("\nDatabase verification: PASS")


if __name__ == "__main__":
    main()
