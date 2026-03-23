"""
PostgreSQL DataSource - Database metadata and query operations

Provides async wrapper methods for PostgreSQL operations:
- Database and schema operations
- Table and view metadata
- Column information
- Foreign key relationships
- Index information
- Table statistics for change detection
"""

import logging
from typing import Optional

from app.sources.client.postgres.postgres import PostgresClient, PostgresResponse

logger = logging.getLogger(__name__)


class PostgresDataSource:
    """PostgreSQL DataSource for database operations.

    Provides methods for fetching metadata and executing queries against PostgreSQL.
    All methods are async and use the asyncpg-backed PostgresClient.
    """

    def __init__(self, client: PostgresClient) -> None:
        logger.debug("🔧 [PostgresDataSource] __init__ called")
        self._client = client
        logger.info("🔧 [PostgresDataSource] Initialized successfully")

    def get_data_source(self) -> "PostgresDataSource":
        return self

    def get_client(self) -> PostgresClient:
        return self._client

    async def test_connection(self) -> PostgresResponse:
        """Test the database connection."""
        logger.debug("🔧 [PostgresDataSource] test_connection called")
        query = "SELECT version() AS version, current_database() AS database, current_user AS user"
        try:
            results = await self._client.execute_query(query)
            logger.info("🔧 [PostgresDataSource] Connection test successful")
            return PostgresResponse(
                success=True,
                data=results[0] if results else {},
                message="Connection successful",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] Connection test failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Connection test failed",
            )

    async def list_databases(self) -> PostgresResponse:
        """List all accessible databases on the server."""
        logger.debug("🔧 [PostgresDataSource] list_databases called")
        query = """
            SELECT
                datname AS name,
                pg_encoding_to_char(encoding) AS encoding,
                datcollate AS collation
            FROM pg_database
            WHERE datistemplate = false
            ORDER BY datname;
        """
        try:
            results = await self._client.execute_query(query)
            logger.debug(f"🔧 [PostgresDataSource] Found {len(results)} databases")
            return PostgresResponse(
                success=True,
                data=results,
                message=f"Successfully listed {len(results)} databases",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] list_databases failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Failed to list databases",
            )

    async def list_schemas(self) -> PostgresResponse:
        """List all user-visible schemas in the current database."""
        logger.debug("🔧 [PostgresDataSource] list_schemas called")
        query = """
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
              AND schema_name NOT LIKE 'pg_temp_%'
              AND schema_name NOT LIKE 'pg_toast_temp_%'
            ORDER BY schema_name;
        """
        try:
            results = await self._client.execute_query(query)
            logger.debug(f"🔧 [PostgresDataSource] Found {len(results)} schemas")
            return PostgresResponse(
                success=True,
                data=results,
                message=f"Successfully listed {len(results)} schemas",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] list_schemas failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Failed to list schemas",
            )

    async def list_tables(self, schema: Optional[str] = "public") -> PostgresResponse:
        """List all base tables in a schema.

        Args:
            schema: Schema name. Defaults to 'public'.
        """
        schema = schema or "public"
        logger.debug(f"🔧 [PostgresDataSource] list_tables called for schema: {schema}")
        query = """
            SELECT
                table_name AS name,
                table_schema AS schema
            FROM information_schema.tables
            WHERE table_schema = $1
              AND table_type = 'BASE TABLE'
            ORDER BY table_name;
        """
        try:
            results = await self._client.execute_query(query, (schema,))
            logger.debug(f"🔧 [PostgresDataSource] Found {len(results)} tables")
            return PostgresResponse(
                success=True,
                data=results,
                message=f"Successfully listed {len(results)} tables",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] list_tables failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Failed to list tables",
            )

    async def get_table_info(
        self, table: str, schema: Optional[str] = "public"
    ) -> PostgresResponse:
        """Get detailed column information for a table.

        Args:
            table: Table name
            schema: Schema name. Defaults to 'public'.
        """
        schema = schema or "public"
        logger.debug(
            f"🔧 [PostgresDataSource] get_table_info called for {schema}.{table}"
        )

        columns_query = """
            SELECT
                c.column_name AS name,
                c.data_type,
                c.udt_name,
                c.character_maximum_length,
                c.numeric_precision,
                c.numeric_scale,
                c.datetime_precision,
                (c.is_nullable = 'YES') AS nullable,
                c.column_default AS default
            FROM information_schema.columns c
            WHERE c.table_schema = $1 AND c.table_name = $2
            ORDER BY c.ordinal_position;
        """

        pk_query = """
            SELECT kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
              AND tc.table_schema = kcu.table_schema
              AND tc.table_name = kcu.table_name
            WHERE tc.constraint_type = 'PRIMARY KEY'
              AND tc.table_schema = $1
              AND tc.table_name = $2
            ORDER BY kcu.ordinal_position;
        """

        unique_query = """
            SELECT DISTINCT kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
              AND tc.table_schema = kcu.table_schema
              AND tc.table_name = kcu.table_name
            WHERE tc.constraint_type = 'UNIQUE'
              AND tc.table_schema = $1
              AND tc.table_name = $2;
        """

        try:
            columns = await self._client.execute_query(columns_query, (schema, table))
            if not columns:
                return PostgresResponse(
                    success=False,
                    error="Table not found",
                    message=f"Table {schema}.{table} not found",
                )
            pk_rows = await self._client.execute_query(pk_query, (schema, table))
            unique_rows = await self._client.execute_query(unique_query, (schema, table))

            pk_cols = {row["column_name"] for row in pk_rows}
            unique_cols = {row["column_name"] for row in unique_rows}
            for col in columns:
                col["is_primary_key"] = col["name"] in pk_cols
                col["is_unique"] = col["name"] in unique_cols

            logger.debug(f"🔧 [PostgresDataSource] Table has {len(columns)} columns")
            return PostgresResponse(
                success=True,
                data={"table": table, "schema": schema, "columns": columns},
                message=f"Successfully retrieved table info for {schema}.{table}",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] get_table_info failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Failed to get table info",
            )

    async def list_views(self, schema: Optional[str] = "public") -> PostgresResponse:
        """List all views in a schema.

        Args:
            schema: Schema name. Defaults to 'public'.
        """
        schema = schema or "public"
        logger.debug(f"🔧 [PostgresDataSource] list_views called for schema: {schema}")
        query = """
            SELECT
                table_name AS name,
                table_schema AS schema,
                view_definition AS definition
            FROM information_schema.views
            WHERE table_schema = $1
            ORDER BY table_name;
        """
        try:
            results = await self._client.execute_query(query, (schema,))
            logger.debug(f"🔧 [PostgresDataSource] Found {len(results)} views")
            return PostgresResponse(
                success=True,
                data=results,
                message=f"Successfully listed {len(results)} views",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] list_views failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Failed to list views",
            )

    async def get_foreign_keys(
        self, table: str, schema: Optional[str] = "public"
    ) -> PostgresResponse:
        """Get foreign key relationships for a table.

        Args:
            table: Table name
            schema: Schema name. Defaults to 'public'.
        """
        schema = schema or "public"
        logger.debug(
            f"🔧 [PostgresDataSource] get_foreign_keys called for {schema}.{table}"
        )
        query = """
            SELECT
                kcu.constraint_name,
                kcu.column_name,
                ccu.table_schema AS foreign_schema,
                ccu.table_name AS foreign_table_name,
                ccu.column_name AS foreign_column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
              AND tc.table_schema = kcu.table_schema
              AND tc.table_name = kcu.table_name
            JOIN information_schema.constraint_column_usage ccu
              ON ccu.constraint_name = tc.constraint_name
              AND ccu.table_schema = tc.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
              AND tc.table_schema = $1
              AND tc.table_name = $2;
        """
        try:
            results = await self._client.execute_query(query, (schema, table))
            logger.debug(f"🔧 [PostgresDataSource] Found {len(results)} foreign keys")
            return PostgresResponse(
                success=True,
                data=results,
                message=f"Successfully retrieved foreign keys for {schema}.{table}",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] get_foreign_keys failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Failed to get foreign keys",
            )

    async def get_primary_keys(
        self, table: str, schema: Optional[str] = "public"
    ) -> PostgresResponse:
        """Get primary key columns for a table.

        Args:
            table: Table name
            schema: Schema name. Defaults to 'public'.
        """
        schema = schema or "public"
        logger.debug(
            f"🔧 [PostgresDataSource] get_primary_keys called for {schema}.{table}"
        )
        query = """
            SELECT kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
              AND tc.table_schema = kcu.table_schema
              AND tc.table_name = kcu.table_name
            WHERE tc.constraint_type = 'PRIMARY KEY'
              AND tc.table_schema = $1
              AND tc.table_name = $2
            ORDER BY kcu.ordinal_position;
        """
        try:
            results = await self._client.execute_query(query, (schema, table))
            logger.debug(
                f"🔧 [PostgresDataSource] Found {len(results)} primary key columns"
            )
            return PostgresResponse(
                success=True,
                data=results,
                message=f"Successfully retrieved primary keys for {schema}.{table}",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] get_primary_keys failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Failed to get primary keys",
            )

    async def get_table_stats(
        self, schemas: Optional[list[str]] = None
    ) -> PostgresResponse:
        """Get table statistics for change detection.

        Uses pg_stat_user_tables for live/dead tuple counts and last vacuum/analyze times.

        Args:
            schemas: Optional list of schema names to filter.
                     If None, returns stats for all user schemas.
        """
        logger.debug("🔧 [PostgresDataSource] get_table_stats called")
        query = """
            SELECT
                schemaname AS schema_name,
                relname AS table_name,
                n_live_tup,
                n_dead_tup,
                last_vacuum,
                last_autovacuum,
                last_analyze,
                last_autoanalyze
            FROM pg_stat_user_tables
        """
        params = None
        if schemas:
            placeholders = ", ".join(f"${i + 1}" for i in range(len(schemas)))
            query += f" WHERE schemaname IN ({placeholders})"
            params = tuple(schemas)
        query += " ORDER BY schemaname, relname;"

        try:
            results = await self._client.execute_query(query, params)
            logger.debug(
                f"🔧 [PostgresDataSource] Found stats for {len(results)} tables"
            )
            return PostgresResponse(
                success=True,
                data=results,
                message=f"Successfully retrieved stats for {len(results)} tables",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] get_table_stats failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Failed to get table stats",
            )

    async def execute_query(
        self, query: str, params: Optional[tuple] = None
    ) -> PostgresResponse:
        """Execute a custom SQL query.

        Args:
            query: SQL query to execute
            params: Optional positional parameters (asyncpg-style $1, $2, ...)
        """
        logger.debug("🔧 [PostgresDataSource] execute_query called")
        try:
            results = await self._client.execute_query(query, params)
            logger.debug(
                f"🔧 [PostgresDataSource] Query returned {len(results)} rows"
            )
            return PostgresResponse(
                success=True,
                data=results,
                message=f"Query executed successfully, {len(results)} rows returned",
            )
        except Exception as e:
            logger.error(f"🔧 [PostgresDataSource] execute_query failed: {e}")
            return PostgresResponse(
                success=False,
                error=str(e),
                message="Query execution failed",
            )
