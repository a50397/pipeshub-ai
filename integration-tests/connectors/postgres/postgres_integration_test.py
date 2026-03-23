"""
PostgreSQL Connector — Integration Test
=======================================

Tests PostgresClient and PostgresDataSource directly against a real
PostgreSQL instance.  No Pipeshub API or Neo4j required.

Environment variables (set in integration-tests/.env.local):
    TEST_POSTGRES_HOST      (default: localhost)
    TEST_POSTGRES_PORT      (default: 5432)
    TEST_POSTGRES_USER      (default: postgres)
    TEST_POSTGRES_PASSWORD  (required)
    TEST_POSTGRES_DATABASE  (default: postgres)

Run:
    cd integration-tests
    pytest connectors/postgres/postgres_integration_test.py -v
"""

import logging
import os
import sys
from pathlib import Path
from typing import AsyncGenerator

import pytest

_ROOT = Path(__file__).resolve().parents[3]
_BACKEND = _ROOT / "backend" / "python"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.sources.client.postgres.postgres import PostgresClient, PostgresConfig  # noqa: E402
from app.sources.external.postgres.postgres_ import PostgresDataSource  # noqa: E402

logger = logging.getLogger("postgres-integration-test")

# ---------------------------------------------------------------------------
# Test schema / objects — isolated so they never touch production data
# ---------------------------------------------------------------------------
_TEST_SCHEMA = "pipeshub_test"
_TEST_TABLE = "orders"
_TEST_VIEW = "recent_orders"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def pg_credentials() -> dict:
    password = os.getenv("TEST_POSTGRES_PASSWORD")
    if not password:
        pytest.skip("TEST_POSTGRES_PASSWORD not set — skipping Postgres integration tests.")
    return {
        "host": os.getenv("TEST_POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("TEST_POSTGRES_PORT", "5432")),
        "user": os.getenv("TEST_POSTGRES_USER", "postgres"),
        "password": password,
        "database": os.getenv("TEST_POSTGRES_DATABASE", "postgres"),
    }


@pytest.fixture(scope="module")
async def pg_client(pg_credentials: dict) -> AsyncGenerator[PostgresClient, None]:
    config = PostgresConfig(**pg_credentials)
    client = await config.create_client()
    try:
        yield client
    finally:
        await client.close()


@pytest.fixture(scope="module")
def pg_ds(pg_client: PostgresClient) -> PostgresDataSource:
    return PostgresDataSource(pg_client)


# ---------------------------------------------------------------------------
# Shared state across ordered tests
# ---------------------------------------------------------------------------
_state: dict = {}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.postgres
class TestPostgresConnector:

    # ── 1. Basic connectivity ─────────────────────────────────────────────

    @pytest.mark.order(1)
    async def test_01_connection(self, pg_ds: PostgresDataSource) -> None:
        """Server responds and returns version info."""
        resp = await pg_ds.test_connection()
        assert resp.success, f"Connection failed: {resp.error}"
        assert isinstance(resp.data, dict)
        assert "version" in resp.data
        assert "database" in resp.data
        logger.info("✅ Connected: %s", resp.data.get("version", "")[:40])

    # ── 2. List databases ─────────────────────────────────────────────────

    @pytest.mark.order(2)
    async def test_02_list_databases(self, pg_ds: PostgresDataSource) -> None:
        """At least one database is visible."""
        resp = await pg_ds.list_databases()
        assert resp.success, f"list_databases failed: {resp.error}"
        assert isinstance(resp.data, list)
        assert len(resp.data) >= 1
        names = [r["name"] for r in resp.data]
        logger.info("✅ Databases: %s", names)

    # ── 3. Setup — create isolated schema, table, view ───────────────────

    @pytest.mark.order(3)
    async def test_03_setup_schema(self, pg_client: PostgresClient) -> None:
        """Create the test schema, table, foreign-key table, view, and seed data."""
        conn = pg_client._connection
        assert conn is not None

        await conn.execute(f'DROP SCHEMA IF EXISTS "{_TEST_SCHEMA}" CASCADE')
        await conn.execute(f'CREATE SCHEMA "{_TEST_SCHEMA}"')

        # Parent table (for FK reference)
        await conn.execute(f"""
            CREATE TABLE "{_TEST_SCHEMA}"."customers" (
                id      SERIAL PRIMARY KEY,
                name    TEXT NOT NULL,
                email   TEXT UNIQUE NOT NULL
            )
        """)

        # Main test table
        await conn.execute(f"""
            CREATE TABLE "{_TEST_SCHEMA}"."{_TEST_TABLE}" (
                id          SERIAL PRIMARY KEY,
                customer_id INTEGER NOT NULL
                    REFERENCES "{_TEST_SCHEMA}"."customers"(id),
                amount      NUMERIC(10, 2) NOT NULL,
                status      TEXT NOT NULL DEFAULT 'pending',
                created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)

        # View over the table
        await conn.execute(f"""
            CREATE VIEW "{_TEST_SCHEMA}"."{_TEST_VIEW}" AS
            SELECT id, customer_id, amount, status
            FROM   "{_TEST_SCHEMA}"."{_TEST_TABLE}"
            WHERE  status != 'cancelled'
        """)

        # Seed data
        await conn.execute(f"""
            INSERT INTO "{_TEST_SCHEMA}"."customers" (name, email) VALUES
                ('Alice', 'alice@example.com'),
                ('Bob',   'bob@example.com')
        """)
        await conn.execute(f"""
            INSERT INTO "{_TEST_SCHEMA}"."{_TEST_TABLE}" (customer_id, amount, status) VALUES
                (1, 99.99,  'completed'),
                (2, 49.50,  'pending'),
                (1, 199.00, 'completed')
        """)

        _state["schema_created"] = True
        logger.info("✅ Test schema '%s' created with table, view, and seed data", _TEST_SCHEMA)

    # ── 4. List schemas ───────────────────────────────────────────────────

    @pytest.mark.order(4)
    async def test_04_list_schemas(self, pg_ds: PostgresDataSource) -> None:
        assert _state.get("schema_created"), "Schema must exist first"
        resp = await pg_ds.list_schemas()
        assert resp.success, f"list_schemas failed: {resp.error}"
        names = [r["schema_name"] for r in resp.data]
        assert _TEST_SCHEMA in names, f"{_TEST_SCHEMA!r} not found in {names}"
        logger.info("✅ Schemas: %s", names)

    # ── 5. List tables ────────────────────────────────────────────────────

    @pytest.mark.order(5)
    async def test_05_list_tables(self, pg_ds: PostgresDataSource) -> None:
        resp = await pg_ds.list_tables(schema=_TEST_SCHEMA)
        assert resp.success, f"list_tables failed: {resp.error}"
        assert isinstance(resp.data, list)
        table_names = [r["name"] for r in resp.data]
        assert _TEST_TABLE in table_names
        assert "customers" in table_names
        # Views must NOT appear in list_tables
        assert _TEST_VIEW not in table_names
        _state["tables"] = table_names
        logger.info("✅ Tables: %s", table_names)

    # ── 6. List views ─────────────────────────────────────────────────────

    @pytest.mark.order(6)
    async def test_06_list_views(self, pg_ds: PostgresDataSource) -> None:
        resp = await pg_ds.list_views(schema=_TEST_SCHEMA)
        assert resp.success, f"list_views failed: {resp.error}"
        view_names = [r["name"] for r in resp.data]
        assert _TEST_VIEW in view_names
        logger.info("✅ Views: %s", view_names)

    # ── 7. Table info (columns + PK/unique flags) ─────────────────────────

    @pytest.mark.order(7)
    async def test_07_get_table_info(self, pg_ds: PostgresDataSource) -> None:
        resp = await pg_ds.get_table_info(table=_TEST_TABLE, schema=_TEST_SCHEMA)
        assert resp.success, f"get_table_info failed: {resp.error}"
        assert isinstance(resp.data, dict)
        columns = resp.data["columns"]
        col_names = [c["name"] for c in columns]
        assert "id" in col_names
        assert "customer_id" in col_names
        assert "amount" in col_names

        pk_col = next(c for c in columns if c["name"] == "id")
        assert pk_col["is_primary_key"] is True

        logger.info("✅ Columns: %s", col_names)

    # ── 8. Primary keys ───────────────────────────────────────────────────

    @pytest.mark.order(8)
    async def test_08_get_primary_keys(self, pg_ds: PostgresDataSource) -> None:
        resp = await pg_ds.get_primary_keys(table=_TEST_TABLE, schema=_TEST_SCHEMA)
        assert resp.success, f"get_primary_keys failed: {resp.error}"
        pk_cols = [r["column_name"] for r in resp.data]
        assert pk_cols == ["id"]
        logger.info("✅ Primary keys: %s", pk_cols)

    # ── 9. Foreign keys ───────────────────────────────────────────────────

    @pytest.mark.order(9)
    async def test_09_get_foreign_keys(self, pg_ds: PostgresDataSource) -> None:
        resp = await pg_ds.get_foreign_keys(table=_TEST_TABLE, schema=_TEST_SCHEMA)
        assert resp.success, f"get_foreign_keys failed: {resp.error}"
        assert len(resp.data) == 1
        fk = resp.data[0]
        assert fk["column_name"] == "customer_id"
        assert fk["foreign_table_name"] == "customers"
        assert fk["foreign_column_name"] == "id"
        logger.info("✅ Foreign keys: %s", resp.data)

    # ── 10. Table stats ───────────────────────────────────────────────────

    @pytest.mark.order(10)
    async def test_10_get_table_stats(self, pg_ds: PostgresDataSource) -> None:
        resp = await pg_ds.get_table_stats(schemas=[_TEST_SCHEMA])
        assert resp.success, f"get_table_stats failed: {resp.error}"
        assert isinstance(resp.data, list)
        table_names = [r["table_name"] for r in resp.data]
        assert _TEST_TABLE in table_names
        assert "customers" in table_names
        logger.info("✅ Table stats returned for: %s", table_names)

    # ── 11. Execute query (SELECT) ────────────────────────────────────────

    @pytest.mark.order(11)
    async def test_11_execute_query_select(self, pg_ds: PostgresDataSource) -> None:
        sql = f'SELECT id, amount, status FROM "{_TEST_SCHEMA}"."{_TEST_TABLE}" ORDER BY id'
        resp = await pg_ds.execute_query(sql)
        assert resp.success, f"execute_query failed: {resp.error}"
        assert isinstance(resp.data, list)
        assert len(resp.data) == 3
        assert resp.data[0]["status"] == "completed"
        logger.info("✅ Query returned %d rows", len(resp.data))

    # ── 12. Execute query (aggregation) ──────────────────────────────────

    @pytest.mark.order(12)
    async def test_12_execute_query_aggregation(self, pg_ds: PostgresDataSource) -> None:
        sql = f"""
            SELECT status, COUNT(*) AS cnt, SUM(amount) AS total
            FROM "{_TEST_SCHEMA}"."{_TEST_TABLE}"
            GROUP BY status
            ORDER BY status
        """
        resp = await pg_ds.execute_query(sql)
        assert resp.success, f"aggregation query failed: {resp.error}"
        rows = {r["status"]: r for r in resp.data}
        assert rows["completed"]["cnt"] == 2
        assert rows["pending"]["cnt"] == 1
        logger.info("✅ Aggregation result: %s", rows)

    # ── 13. Execute query (parameterized) ────────────────────────────────

    @pytest.mark.order(13)
    async def test_13_execute_query_parameterized(self, pg_ds: PostgresDataSource) -> None:
        sql = f'SELECT id FROM "{_TEST_SCHEMA}"."{_TEST_TABLE}" WHERE status = $1'
        resp = await pg_ds.execute_query(sql, params=("completed",))
        assert resp.success, f"parameterized query failed: {resp.error}"
        assert len(resp.data) == 2
        logger.info("✅ Parameterized query returned %d rows", len(resp.data))

    # ── 14. Error handling — bad SQL ──────────────────────────────────────

    @pytest.mark.order(14)
    async def test_14_execute_query_bad_sql(self, pg_ds: PostgresDataSource) -> None:
        resp = await pg_ds.execute_query("SELECT * FROM nonexistent_table_xyz")
        assert not resp.success
        assert resp.error is not None
        logger.info("✅ Bad SQL correctly returned error: %s", resp.error[:60])

    # ── 15. Teardown — drop test schema ──────────────────────────────────

    @pytest.mark.order(15)
    async def test_15_teardown(self, pg_client: PostgresClient) -> None:
        """Drop the test schema and all objects within it."""
        conn = pg_client._connection
        assert conn is not None
        await conn.execute(f'DROP SCHEMA IF EXISTS "{_TEST_SCHEMA}" CASCADE')
        logger.info("✅ Test schema '%s' dropped", _TEST_SCHEMA)

        # Verify it's gone
        resp_ds = PostgresDataSource(pg_client)
        resp = await resp_ds.list_schemas()
        assert resp.success
        names = [r["schema_name"] for r in resp.data]
        assert _TEST_SCHEMA not in names
