"""
SQL DataSource - Database metadata and query operations

Provides async wrapper methods for generic SQL operations using SQLAlchemy:
- Database / schema discovery
- Table and view metadata
- Column information with constraints
- Foreign key relationships
- Query execution
"""

import logging
from typing import Optional

from app.sources.client.sql.sql import SQLClient, SQLResponse

logger = logging.getLogger(__name__)


class SQLDataSource:
    """Generic SQL DataSource for database operations.

    Wraps SQLClient (SQLAlchemy async) to provide schema introspection and
    query execution across MySQL-compatible databases.

    Note: Queries use INFORMATION_SCHEMA which is standard across MySQL,
    MariaDB, and Microsoft SQL Server.
    """

    def __init__(self, client: SQLClient) -> None:
        """Initialize with SQL client.

        Args:
            client: SQLClient instance with configured connection
        """
        logger.debug("🔧 [SQLDataSource] __init__ called")
        self._client = client
        logger.info("🔧 [SQLDataSource] Initialized successfully")

    def get_data_source(self) -> "SQLDataSource":
        """Return the data source instance."""
        return self

    def get_client(self) -> SQLClient:
        """Return the underlying SQL client."""
        return self._client

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _ok(self, data, message: str = "") -> SQLResponse:
        return SQLResponse(success=True, data=data, message=message)

    def _err(self, error: str, message: str = "") -> SQLResponse:
        return SQLResponse(success=False, error=error, message=message)

    # ------------------------------------------------------------------
    # Connectivity
    # ------------------------------------------------------------------

    async def test_connection(self) -> SQLResponse:
        """Test the database connection and return server info."""
        logger.debug("🔧 [SQLDataSource] test_connection called")
        try:
            rows = await self._client.execute_query(
                "SELECT VERSION() AS version, DATABASE() AS `database`, USER() AS user"
            )
            logger.info("🔧 [SQLDataSource] Connection test successful")
            return self._ok(rows[0] if rows else {}, "Connection successful")
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] test_connection failed: {e}")
            return self._err(str(e), "Connection test failed")

    # ------------------------------------------------------------------
    # Database / schema discovery
    # ------------------------------------------------------------------

    async def list_databases(self) -> SQLResponse:
        """List all accessible databases (excludes system schemas)."""
        logger.debug("🔧 [SQLDataSource] list_databases called")
        sql = """
            SELECT
                SCHEMA_NAME AS name,
                DEFAULT_CHARACTER_SET_NAME AS charset,
                DEFAULT_COLLATION_NAME AS collation
            FROM INFORMATION_SCHEMA.SCHEMATA
            WHERE SCHEMA_NAME NOT IN (
                'information_schema', 'performance_schema', 'mysql', 'sys'
            )
            ORDER BY SCHEMA_NAME
        """
        try:
            rows = await self._client.execute_query(sql)
            logger.debug(f"🔧 [SQLDataSource] Found {len(rows)} databases")
            return self._ok(rows, f"Successfully listed {len(rows)} databases")
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] list_databases failed: {e}")
            return self._err(str(e), "Failed to list databases")

    # ------------------------------------------------------------------
    # Tables & views
    # ------------------------------------------------------------------

    async def list_tables(self, database: Optional[str] = None) -> SQLResponse:
        """List all base tables in a database.

        Args:
            database: Database name. Defaults to the connected database.
        """
        database = database or self._client.database
        logger.debug(f"🔧 [SQLDataSource] list_tables called for database={database}")
        sql = """
            SELECT
                TABLE_NAME AS name,
                TABLE_SCHEMA AS `database`,
                TABLE_TYPE AS type
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA = :db
              AND TABLE_TYPE = 'BASE TABLE'
            ORDER BY TABLE_NAME
        """
        try:
            rows = await self._client.execute_query(sql, {"db": database})
            logger.debug(f"🔧 [SQLDataSource] Found {len(rows)} tables")
            return self._ok(rows, f"Successfully listed {len(rows)} tables")
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] list_tables failed: {e}")
            return self._err(str(e), "Failed to list tables")

    async def list_views(self, database: Optional[str] = None) -> SQLResponse:
        """List all views in a database.

        Args:
            database: Database name. Defaults to the connected database.
        """
        database = database or self._client.database
        logger.debug(f"🔧 [SQLDataSource] list_views called for database={database}")
        sql = """
            SELECT
                TABLE_NAME AS name,
                TABLE_SCHEMA AS `database`,
                VIEW_DEFINITION AS definition
            FROM INFORMATION_SCHEMA.VIEWS
            WHERE TABLE_SCHEMA = :db
            ORDER BY TABLE_NAME
        """
        try:
            rows = await self._client.execute_query(sql, {"db": database})
            logger.debug(f"🔧 [SQLDataSource] Found {len(rows)} views")
            return self._ok(rows, f"Successfully listed {len(rows)} views")
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] list_views failed: {e}")
            return self._err(str(e), "Failed to list views")

    # ------------------------------------------------------------------
    # Column / key metadata
    # ------------------------------------------------------------------

    async def get_table_info(
        self, table: str, database: Optional[str] = None
    ) -> SQLResponse:
        """Get detailed column metadata for a table.

        Returns column names, types, nullability, defaults, and PK/unique flags.

        Args:
            table: Table name
            database: Database name. Defaults to the connected database.
        """
        database = database or self._client.database
        logger.debug(f"🔧 [SQLDataSource] get_table_info called for {database}.{table}")

        col_sql = """
            SELECT
                c.COLUMN_NAME AS name,
                c.DATA_TYPE AS data_type,
                c.COLUMN_TYPE AS column_type,
                c.CHARACTER_MAXIMUM_LENGTH AS character_maximum_length,
                c.NUMERIC_PRECISION AS numeric_precision,
                c.NUMERIC_SCALE AS numeric_scale,
                c.DATETIME_PRECISION AS datetime_precision,
                CASE WHEN c.IS_NULLABLE = 'YES' THEN 1 ELSE 0 END AS nullable,
                c.COLUMN_DEFAULT AS `default`
            FROM INFORMATION_SCHEMA.COLUMNS c
            WHERE c.TABLE_SCHEMA = :db AND c.TABLE_NAME = :tbl
            ORDER BY c.ORDINAL_POSITION
        """

        unique_sql = """
            SELECT DISTINCT kcu.COLUMN_NAME AS column_name
            FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
            JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
              ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
             AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA
             AND tc.TABLE_NAME = kcu.TABLE_NAME
            WHERE tc.CONSTRAINT_TYPE = 'UNIQUE'
              AND tc.TABLE_SCHEMA = :db
              AND tc.TABLE_NAME = :tbl
        """

        pk_sql = """
            SELECT kcu.COLUMN_NAME AS column_name
            FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
            JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
              ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
             AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA
             AND tc.TABLE_NAME = kcu.TABLE_NAME
            WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
              AND tc.TABLE_SCHEMA = :db
              AND tc.TABLE_NAME = :tbl
            ORDER BY kcu.ORDINAL_POSITION
        """

        params = {"db": database, "tbl": table}
        try:
            columns = await self._client.execute_query(col_sql, params)
            if not columns:
                return self._err("Table not found", f"Table {database}.{table} not found")

            pk_rows = await self._client.execute_query(pk_sql, params)
            unique_rows = await self._client.execute_query(unique_sql, params)

            pk_set = {r["column_name"] for r in pk_rows}
            unique_set = {r["column_name"] for r in unique_rows}

            for col in columns:
                col["is_primary_key"] = col["name"] in pk_set
                col["is_unique"] = col["name"] in unique_set

            logger.debug(f"🔧 [SQLDataSource] Table has {len(columns)} columns")
            return self._ok(
                {"table": table, "database": database, "columns": columns},
                f"Successfully retrieved table info for {database}.{table}",
            )
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] get_table_info failed: {e}")
            return self._err(str(e), "Failed to get table info")

    async def get_primary_keys(
        self, table: str, database: Optional[str] = None
    ) -> SQLResponse:
        """Get primary key columns for a table.

        Args:
            table: Table name
            database: Database name. Defaults to the connected database.
        """
        database = database or self._client.database
        logger.debug(f"🔧 [SQLDataSource] get_primary_keys called for {database}.{table}")
        sql = """
            SELECT kcu.COLUMN_NAME AS column_name
            FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
            JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
              ON tc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
             AND tc.TABLE_SCHEMA = kcu.TABLE_SCHEMA
             AND tc.TABLE_NAME = kcu.TABLE_NAME
            WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
              AND tc.TABLE_SCHEMA = :db
              AND tc.TABLE_NAME = :tbl
            ORDER BY kcu.ORDINAL_POSITION
        """
        try:
            rows = await self._client.execute_query(sql, {"db": database, "tbl": table})
            logger.debug(f"🔧 [SQLDataSource] Found {len(rows)} primary key columns")
            return self._ok(rows, f"Successfully retrieved primary keys for {database}.{table}")
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] get_primary_keys failed: {e}")
            return self._err(str(e), "Failed to get primary keys")

    async def get_foreign_keys(
        self, table: str, database: Optional[str] = None
    ) -> SQLResponse:
        """Get foreign key relationships for a table.

        Args:
            table: Table name
            database: Database name. Defaults to the connected database.
        """
        database = database or self._client.database
        logger.debug(f"🔧 [SQLDataSource] get_foreign_keys called for {database}.{table}")
        sql = """
            SELECT
                kcu.CONSTRAINT_NAME AS constraint_name,
                kcu.COLUMN_NAME AS column_name,
                kcu.REFERENCED_TABLE_SCHEMA AS foreign_database,
                kcu.REFERENCED_TABLE_NAME AS foreign_table_name,
                kcu.REFERENCED_COLUMN_NAME AS foreign_column_name
            FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu
            JOIN INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
              ON kcu.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
             AND kcu.TABLE_SCHEMA = tc.TABLE_SCHEMA
             AND kcu.TABLE_NAME = tc.TABLE_NAME
            WHERE tc.CONSTRAINT_TYPE = 'FOREIGN KEY'
              AND kcu.TABLE_SCHEMA = :db
              AND kcu.TABLE_NAME = :tbl
        """
        try:
            rows = await self._client.execute_query(sql, {"db": database, "tbl": table})
            logger.debug(f"🔧 [SQLDataSource] Found {len(rows)} foreign keys")
            return self._ok(rows, f"Successfully retrieved foreign keys for {database}.{table}")
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] get_foreign_keys failed: {e}")
            return self._err(str(e), "Failed to get foreign keys")

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    async def get_table_stats(
        self, databases: Optional[list[str]] = None
    ) -> SQLResponse:
        """Get table row-count estimates and last-update times.

        Uses INFORMATION_SCHEMA.TABLES which is standard across MySQL/MariaDB.

        Args:
            databases: Optional list of database names to filter.
        """
        logger.debug("🔧 [SQLDataSource] get_table_stats called")
        sql = """
            SELECT
                TABLE_SCHEMA AS database_name,
                TABLE_NAME AS table_name,
                TABLE_ROWS AS n_live_tup,
                UPDATE_TIME AS last_updated,
                AUTO_INCREMENT AS auto_increment
            FROM INFORMATION_SCHEMA.TABLES
            WHERE TABLE_TYPE = 'BASE TABLE'
              AND TABLE_SCHEMA NOT IN (
                  'information_schema', 'performance_schema', 'mysql', 'sys'
              )
        """
        params: Optional[dict] = None
        if databases:
            placeholders = ", ".join(f":db{i}" for i in range(len(databases)))
            sql += f" AND TABLE_SCHEMA IN ({placeholders})"
            params = {f"db{i}": db for i, db in enumerate(databases)}

        sql += " ORDER BY TABLE_SCHEMA, TABLE_NAME"

        try:
            rows = await self._client.execute_query(sql, params)
            logger.debug(f"🔧 [SQLDataSource] Found stats for {len(rows)} tables")
            return self._ok(rows, f"Successfully retrieved stats for {len(rows)} tables")
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] get_table_stats failed: {e}")
            return self._err(str(e), "Failed to get table stats")

    # ------------------------------------------------------------------
    # Query execution
    # ------------------------------------------------------------------

    async def execute_query(
        self, query: str, params: Optional[dict] = None
    ) -> SQLResponse:
        """Execute a custom SQL query.

        Args:
            query: SQL query to execute (use :name style params)
            params: Optional named parameters dict

        Returns:
            SQLResponse with query results
        """
        logger.debug("🔧 [SQLDataSource] execute_query called")
        try:
            rows = await self._client.execute_query(query, params)
            logger.debug(f"🔧 [SQLDataSource] Query returned {len(rows)} rows")
            return self._ok(rows, f"Query executed successfully, {len(rows)} rows returned")
        except Exception as e:
            logger.error(f"🔧 [SQLDataSource] execute_query failed: {e}")
            return self._err(str(e), "Query execution failed")
