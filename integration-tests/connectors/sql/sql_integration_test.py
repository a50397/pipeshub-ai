"""
SQL Connector — Integration Test
=================================

Tests SQLClient and SQLDataSource directly against a real MySQL-compatible
instance (MySQL or MariaDB).  No Pipeshub API or Neo4j required.

Environment variables (set in integration-tests/.env.local):
    TEST_SQL_HOST      (default: localhost)
    TEST_SQL_PORT      (default: 3306)
    TEST_SQL_USER      (default: root)
    TEST_SQL_PASSWORD  (required)
    TEST_SQL_DATABASE  (default: mysql)
    TEST_SQL_DIALECT   (default: mysql — use "mariadb" for MariaDB)

Run:
    cd integration-tests
    pytest connectors/sql/sql_integration_test.py -v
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

from app.sources.client.sql.sql import SQLClient, _build_url  # noqa: E402
from app.sources.external.sql.sql_ import SQLDataSource       # noqa: E402

logger = logging.getLogger("sql-integration-test")

# ---------------------------------------------------------------------------
# Test objects — isolated so they never touch production data
# ---------------------------------------------------------------------------
_TEST_DB = "pipeshub_test"
_TEST_TABLE = "orders"
_TEST_VIEW = "recent_orders"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def sql_credentials() -> dict:
    password = os.getenv("TEST_SQL_PASSWORD")
    if not password:
        pytest.skip("TEST_SQL_PASSWORD not set — skipping SQL integration tests.")
    return {
        "host": os.getenv("TEST_SQL_HOST", "localhost"),
        "port": int(os.getenv("TEST_SQL_PORT", "3306")),
        "user": os.getenv("TEST_SQL_USER", "root"),
        "password": password,
        "database": os.getenv("TEST_SQL_DATABASE", "mysql"),
        "dialect": os.getenv("TEST_SQL_DIALECT", "mysql"),
    }


@pytest.fixture(scope="module")
async def sql_client(sql_credentials: dict) -> AsyncGenerator[SQLClient, None]:
    creds = sql_credentials
    url = _build_url(
        dialect=creds["dialect"],
        host=creds["host"],
        port=creds["port"],
        database=creds["database"],
        user=creds["user"],
        password=creds["password"],
    )
    client = SQLClient(url=url, dialect=creds["dialect"], database=creds["database"])
    await client.connect()
    try:
        yield client
    finally:
        await client.close()


@pytest.fixture(scope="module")
def sql_ds(sql_client: SQLClient) -> SQLDataSource:
    return SQLDataSource(sql_client)


# ---------------------------------------------------------------------------
# Shared state across ordered tests
# ---------------------------------------------------------------------------
_state: dict = {}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.integration
@pytest.mark.sql
class TestSQLConnector:

    # ── 1. Basic connectivity ─────────────────────────────────────────────

    @pytest.mark.order(1)
    async def test_01_connection(self, sql_ds: SQLDataSource) -> None:
        """Server responds and returns version info."""
        resp = await sql_ds.test_connection()
        assert resp.success, f"Connection failed: {resp.error}"
        assert isinstance(resp.data, dict)
        assert "version" in resp.data
        assert "database" in resp.data
        logger.info("✅ Connected: %s", resp.data.get("version", "")[:40])

    # ── 2. List databases ─────────────────────────────────────────────────

    @pytest.mark.order(2)
    async def test_02_list_databases(self, sql_ds: SQLDataSource) -> None:
        """At least one user database is visible."""
        resp = await sql_ds.list_databases()
        assert resp.success, f"list_databases failed: {resp.error}"
        assert isinstance(resp.data, list)
        # system schemas must be filtered out
        names = [r["name"] for r in resp.data]
        for system_db in ("information_schema", "performance_schema", "mysql", "sys"):
            assert system_db not in names, f"System db {system_db!r} should be filtered"
        logger.info("✅ Databases: %s", names)

    # ── 3. Setup — create isolated database, tables, view ────────────────

    @pytest.mark.order(3)
    async def test_03_setup_database(self, sql_client: SQLClient) -> None:
        """Create the test database, tables, view, and seed data."""
        await sql_client.execute_query(f"DROP DATABASE IF EXISTS `{_TEST_DB}`")
        await sql_client.execute_query(f"CREATE DATABASE `{_TEST_DB}`")

        # Parent table (for FK reference)
        await sql_client.execute_query(f"""
            CREATE TABLE `{_TEST_DB}`.`customers` (
                id    INT UNSIGNED NOT NULL AUTO_INCREMENT,
                name  VARCHAR(255) NOT NULL,
                email VARCHAR(255) NOT NULL,
                PRIMARY KEY (id),
                UNIQUE KEY uq_email (email)
            ) ENGINE=InnoDB
        """)

        # Main test table
        await sql_client.execute_query(f"""
            CREATE TABLE `{_TEST_DB}`.`{_TEST_TABLE}` (
                id          INT UNSIGNED NOT NULL AUTO_INCREMENT,
                customer_id INT UNSIGNED NOT NULL,
                amount      DECIMAL(10, 2) NOT NULL,
                status      VARCHAR(50) NOT NULL DEFAULT 'pending',
                created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (id),
                CONSTRAINT fk_orders_customer
                    FOREIGN KEY (customer_id)
                    REFERENCES `{_TEST_DB}`.`customers` (id)
            ) ENGINE=InnoDB
        """)

        # View over the table
        await sql_client.execute_query(f"""
            CREATE VIEW `{_TEST_DB}`.`{_TEST_VIEW}` AS
            SELECT id, customer_id, amount, status
            FROM `{_TEST_DB}`.`{_TEST_TABLE}`
            WHERE status != 'cancelled'
        """)

        # Seed data
        await sql_client.execute_query(f"""
            INSERT INTO `{_TEST_DB}`.`customers` (name, email) VALUES
                ('Alice', 'alice@example.com'),
                ('Bob',   'bob@example.com')
        """)
        await sql_client.execute_query(f"""
            INSERT INTO `{_TEST_DB}`.`{_TEST_TABLE}` (customer_id, amount, status) VALUES
                (1, 99.99,  'completed'),
                (2, 49.50,  'pending'),
                (1, 199.00, 'completed')
        """)

        _state["db_created"] = True
        logger.info("✅ Test database '%s' created with tables, view, and seed data", _TEST_DB)

    # ── 4. List databases includes test db ────────────────────────────────

    @pytest.mark.order(4)
    async def test_04_list_databases_includes_test(self, sql_ds: SQLDataSource) -> None:
        assert _state.get("db_created"), "Test database must exist first"
        resp = await sql_ds.list_databases()
        assert resp.success, f"list_databases failed: {resp.error}"
        names = [r["name"] for r in resp.data]
        assert _TEST_DB in names, f"{_TEST_DB!r} not found in {names}"
        logger.info("✅ Test database visible: %s", names)

    # ── 5. List tables ────────────────────────────────────────────────────

    @pytest.mark.order(5)
    async def test_05_list_tables(self, sql_ds: SQLDataSource) -> None:
        resp = await sql_ds.list_tables(database=_TEST_DB)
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
    async def test_06_list_views(self, sql_ds: SQLDataSource) -> None:
        resp = await sql_ds.list_views(database=_TEST_DB)
        assert resp.success, f"list_views failed: {resp.error}"
        view_names = [r["name"] for r in resp.data]
        assert _TEST_VIEW in view_names
        logger.info("✅ Views: %s", view_names)

    # ── 7. Table info (columns + PK/unique flags) ─────────────────────────

    @pytest.mark.order(7)
    async def test_07_get_table_info(self, sql_ds: SQLDataSource) -> None:
        resp = await sql_ds.get_table_info(table=_TEST_TABLE, database=_TEST_DB)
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
    async def test_08_get_primary_keys(self, sql_ds: SQLDataSource) -> None:
        resp = await sql_ds.get_primary_keys(table=_TEST_TABLE, database=_TEST_DB)
        assert resp.success, f"get_primary_keys failed: {resp.error}"
        pk_cols = [r["column_name"] for r in resp.data]
        assert pk_cols == ["id"]
        logger.info("✅ Primary keys: %s", pk_cols)

    # ── 9. Foreign keys ───────────────────────────────────────────────────

    @pytest.mark.order(9)
    async def test_09_get_foreign_keys(self, sql_ds: SQLDataSource) -> None:
        resp = await sql_ds.get_foreign_keys(table=_TEST_TABLE, database=_TEST_DB)
        assert resp.success, f"get_foreign_keys failed: {resp.error}"
        assert len(resp.data) == 1
        fk = resp.data[0]
        assert fk["column_name"] == "customer_id"
        assert fk["foreign_table_name"] == "customers"
        assert fk["foreign_column_name"] == "id"
        logger.info("✅ Foreign keys: %s", resp.data)

    # ── 10. Table stats ───────────────────────────────────────────────────

    @pytest.mark.order(10)
    async def test_10_get_table_stats(self, sql_ds: SQLDataSource) -> None:
        resp = await sql_ds.get_table_stats(databases=[_TEST_DB])
        assert resp.success, f"get_table_stats failed: {resp.error}"
        assert isinstance(resp.data, list)
        table_names = [r["table_name"] for r in resp.data]
        assert _TEST_TABLE in table_names
        assert "customers" in table_names
        logger.info("✅ Table stats returned for: %s", table_names)

    # ── 11. Execute query (SELECT) ────────────────────────────────────────

    @pytest.mark.order(11)
    async def test_11_execute_query_select(self, sql_ds: SQLDataSource) -> None:
        sql = f"SELECT id, amount, status FROM `{_TEST_DB}`.`{_TEST_TABLE}` ORDER BY id"
        resp = await sql_ds.execute_query(sql)
        assert resp.success, f"execute_query failed: {resp.error}"
        assert isinstance(resp.data, list)
        assert len(resp.data) == 3
        assert resp.data[0]["status"] == "completed"
        logger.info("✅ Query returned %d rows", len(resp.data))

    # ── 12. Execute query (aggregation) ──────────────────────────────────

    @pytest.mark.order(12)
    async def test_12_execute_query_aggregation(self, sql_ds: SQLDataSource) -> None:
        sql = f"""
            SELECT status, COUNT(*) AS cnt, SUM(amount) AS total
            FROM `{_TEST_DB}`.`{_TEST_TABLE}`
            GROUP BY status
            ORDER BY status
        """
        resp = await sql_ds.execute_query(sql)
        assert resp.success, f"aggregation query failed: {resp.error}"
        rows = {r["status"]: r for r in resp.data}
        assert rows["completed"]["cnt"] == 2
        assert rows["pending"]["cnt"] == 1
        logger.info("✅ Aggregation result: %s", rows)

    # ── 13. Execute query (parameterized) ────────────────────────────────

    @pytest.mark.order(13)
    async def test_13_execute_query_parameterized(self, sql_ds: SQLDataSource) -> None:
        sql = f"SELECT id FROM `{_TEST_DB}`.`{_TEST_TABLE}` WHERE status = :status"
        resp = await sql_ds.execute_query(sql, params={"status": "completed"})
        assert resp.success, f"parameterized query failed: {resp.error}"
        assert len(resp.data) == 2
        logger.info("✅ Parameterized query returned %d rows", len(resp.data))

    # ── 14. Error handling — bad SQL ──────────────────────────────────────

    @pytest.mark.order(14)
    async def test_14_execute_query_bad_sql(self, sql_ds: SQLDataSource) -> None:
        resp = await sql_ds.execute_query("SELECT * FROM nonexistent_table_xyz")
        assert not resp.success
        assert resp.error is not None
        logger.info("✅ Bad SQL correctly returned error: %s", resp.error[:60])

    # ── 15. Teardown — drop test database ────────────────────────────────

    @pytest.mark.order(15)
    async def test_15_teardown(self, sql_client: SQLClient) -> None:
        """Drop the test database and all objects within it."""
        await sql_client.execute_query(f"DROP DATABASE IF EXISTS `{_TEST_DB}`")
        logger.info("✅ Test database '%s' dropped", _TEST_DB)

        # Verify it's gone
        ds = SQLDataSource(sql_client)
        resp = await ds.list_databases()
        assert resp.success
        names = [r["name"] for r in resp.data]
        assert _TEST_DB not in names
