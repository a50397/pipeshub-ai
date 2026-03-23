import asyncio
import json
import logging
import time
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.agents.tools.decorator import tool
from app.agents.tools.enums import ParameterType
from app.agents.tools.models import ToolParameter
from app.connectors.core.registry.auth_builder import AuthBuilder, AuthType
from app.connectors.core.registry.tool_builder import (
    ToolsetBuilder,
    ToolsetCategory,
)
from app.connectors.core.registry.types import AuthField
from app.modules.agents.qna.chat_state import ChatState
from app.sources.client.sql.sql import SQLClient
from app.sources.external.sql.sql_ import SQLDataSource
from app.utils.conversation_tasks import register_task

logger = logging.getLogger(__name__)


class FetchDBSchemaInput(BaseModel):
    """Input schema for fetch_db_schema."""

    database_name: Optional[str] = Field(default=None, description="Database name")
    include_views: bool = Field(default=True, description="Include view definitions")


class GetTablesSchemaInput(BaseModel):
    """Input schema for get_tables_schema."""

    tables: list[str] = Field(..., description="List of table names")
    database_name: Optional[str] = Field(default=None, description="Database name")


class ExecuteQueryInput(BaseModel):
    """Input schema for execute_query."""

    query: str = Field(..., description="SQL query to execute")


class ListTablesInput(BaseModel):
    """Input schema for list_tables."""

    database_name: Optional[str] = Field(default=None, description="Database name")


@ToolsetBuilder("SQL")\
    .in_group("Database")\
    .with_description("Generic SQL toolset for schema introspection and SQL execution (MySQL and compatible databases)")\
    .with_category(ToolsetCategory.DATABASE)\
    .with_auth([
        AuthBuilder.type(AuthType.BASIC_AUTH).fields([
            AuthField(
                name="host",
                display_name="Host",
                placeholder="localhost",
                description="Database server host",
                field_type="TEXT",
                required=True,
                usage="CONFIGURE",
                max_length=500,
                is_secret=False,
            ),
            AuthField(
                name="port",
                display_name="Port",
                placeholder="3306",
                description="Database server port",
                field_type="TEXT",
                required=True,
                usage="CONFIGURE",
                max_length=10,
                is_secret=False,
            ),
            AuthField(
                name="database",
                display_name="Database",
                placeholder="mydb",
                description="Default database name (optional but recommended)",
                field_type="TEXT",
                required=False,
                usage="CONFIGURE",
                max_length=200,
                is_secret=False,
            ),
            AuthField(
                name="dialect",
                display_name="Dialect",
                placeholder="mysql",
                description="Database dialect (mysql, mariadb)",
                field_type="TEXT",
                required=False,
                usage="CONFIGURE",
                max_length=50,
                is_secret=False,
            ),
            AuthField(
                name="username",
                display_name="Username",
                placeholder="root",
                description="Database username",
                field_type="TEXT",
                required=True,
                usage="AUTHENTICATE",
                max_length=200,
                is_secret=False,
            ),
            AuthField(
                name="password",
                display_name="Password",
                placeholder="Enter password",
                description="Database password",
                field_type="PASSWORD",
                required=False,
                usage="AUTHENTICATE",
                max_length=500,
                is_secret=True,
            ),
            AuthField(
                name="ssl_ca",
                display_name="SSL CA Certificate",
                placeholder="/path/to/ca.pem",
                description="Path to CA certificate file for SSL/TLS connections (optional)",
                field_type="TEXT",
                required=False,
                usage="CONFIGURE",
                max_length=1000,
                is_secret=False,
            ),
        ])
    ])\
    .configure(lambda builder: builder.with_icon("/assets/icons/connectors/sql.svg"))\
    .build_decorator()
class SQL:
    """Generic SQL tools exposed to agents."""

    def __init__(self, client: SQLClient, state: ChatState) -> None:
        self.client = SQLDataSource(client)
        self.chat_state = state

    def _result(self, success: bool, payload: dict[str, Any]) -> tuple[bool, str]:
        return success, json.dumps(payload, default=str)

    @tool(
        app_name="sql",
        tool_name="list_tables",
        description="List tables in a SQL database",
        args_schema=ListTablesInput,
        parameters=[
            ToolParameter(
                name="database_name",
                type=ParameterType.STRING,
                description="Database name (uses configured default if omitted)",
                required=False,
            ),
        ],
        returns="JSON list of tables",
    )
    async def list_tables(self, database_name: Optional[str] = None) -> tuple[bool, str]:
        try:
            resp = await self.client.list_tables(database=database_name)
            if not resp.success:
                return self._result(False, {
                    "error": resp.error or "Failed to list tables",
                    "message": resp.message,
                })
            tables = resp.data if isinstance(resp.data, list) else []
            return self._result(True, {
                "message": resp.message or "Tables fetched successfully",
                "database": database_name,
                "table_count": len(tables),
                "tables": tables,
            })
        except Exception as e:
            logger.error(f"list_tables failed: {e}")
            return self._result(False, {"error": str(e)})

    @tool(
        app_name="sql",
        tool_name="get_tables_schema",
        description="Fetch schema (columns, primary keys, foreign keys) for a list of tables",
        args_schema=GetTablesSchemaInput,
        parameters=[
            ToolParameter(
                name="tables",
                type=ParameterType.LIST,
                description="List of table names",
                required=True,
            ),
            ToolParameter(
                name="database_name",
                type=ParameterType.STRING,
                description="Database name (uses configured default if omitted)",
                required=False,
            ),
        ],
        returns="JSON schema payload for the requested tables",
    )
    async def get_tables_schema(
        self,
        tables: list[str],
        database_name: Optional[str] = None,
    ) -> tuple[bool, str]:
        try:
            if not tables:
                return self._result(False, {"error": "Missing required parameter: tables"})

            table_payload: list[dict[str, Any]] = []

            for table_name in tables:
                if not table_name:
                    continue

                info_resp = await self.client.get_table_info(
                    table=table_name, database=database_name
                )
                if not info_resp.success:
                    table_payload.append({
                        "name": table_name,
                        "error": info_resp.error or "Failed to fetch table info",
                    })
                    continue

                table_info = info_resp.data if isinstance(info_resp.data, dict) else {"name": table_name}

                fk_resp = await self.client.get_foreign_keys(
                    table=table_name, database=database_name
                )
                table_info["foreign_keys"] = fk_resp.data if fk_resp.success else []
                table_payload.append(table_info)

            return self._result(True, {
                "message": "Table schemas fetched successfully",
                "database": database_name,
                "table_count": len(table_payload),
                "tables": table_payload,
            })
        except Exception as e:
            logger.error(f"get_tables_schema failed: {e}")
            return self._result(False, {"error": str(e)})

    @tool(
        app_name="sql",
        tool_name="fetch_db_schema",
        description="Fetch complete schema for a SQL database: tables, columns, constraints and views",
        args_schema=FetchDBSchemaInput,
        parameters=[
            ToolParameter(
                name="database_name",
                type=ParameterType.STRING,
                description="Database name (uses configured default if omitted)",
                required=False,
            ),
            ToolParameter(
                name="include_views",
                type=ParameterType.BOOLEAN,
                description="Include view definitions",
                required=False,
            ),
        ],
        returns="JSON schema payload",
    )
    async def fetch_db_schema(
        self,
        database_name: Optional[str] = None,
        include_views: bool = True,
    ) -> tuple[bool, str]:
        try:
            tables_resp = await self.client.list_tables(database=database_name)
            if not tables_resp.success:
                return self._result(False, {
                    "error": tables_resp.error or "Failed to list tables",
                    "message": tables_resp.message,
                })

            table_payload: list[dict[str, Any]] = []
            for table in tables_resp.data or []:
                table_name = table.get("name")
                if not table_name:
                    continue

                info_resp = await self.client.get_table_info(
                    table=table_name, database=database_name
                )
                if not info_resp.success:
                    table_payload.append({
                        "name": table_name,
                        "error": info_resp.error or "Failed to fetch table info",
                    })
                    continue

                table_info = info_resp.data if isinstance(info_resp.data, dict) else {"name": table_name}
                fk_resp = await self.client.get_foreign_keys(
                    table=table_name, database=database_name
                )
                table_info["foreign_keys"] = fk_resp.data if fk_resp.success else []
                table_payload.append(table_info)

            view_payload: list[dict[str, Any]] = []
            if include_views:
                views_resp = await self.client.list_views(database=database_name)
                if views_resp.success and isinstance(views_resp.data, list):
                    view_payload = views_resp.data

            return self._result(True, {
                "message": "Schema fetched successfully",
                "database": database_name,
                "tables": table_payload,
                "views": view_payload,
                "table_count": len(table_payload),
                "view_count": len(view_payload),
            })
        except Exception as e:
            logger.error(f"fetch_db_schema failed: {e}")
            return self._result(False, {"error": str(e)})

    @tool(
        app_name="sql",
        tool_name="execute_query",
        description="Execute a SQL query against the configured database",
        args_schema=ExecuteQueryInput,
        parameters=[
            ToolParameter(
                name="query",
                type=ParameterType.STRING,
                description="SQL query to execute (use :name style for named parameters)",
                required=True,
            ),
        ],
        returns="JSON query response including row count and data",
    )
    async def execute_query(self, query: str) -> tuple[bool, str]:
        try:
            if not query:
                return self._result(False, {"error": "Missing required parameter: query"})

            query_resp = await self.client.execute_query(query=query)
            if not query_resp.success:
                return self._result(False, {
                    "error": query_resp.error or "Query execution failed",
                    "message": query_resp.message,
                })

            rows = query_resp.data if isinstance(query_resp.data, list) else []
            DISPLAY_LIMIT = 100
            displayed_rows = rows[:DISPLAY_LIMIT]
            result_payload: dict[str, Any] = {
                "message": query_resp.message or "Query executed successfully",
                "row_count": len(rows),
                "data": displayed_rows,
            }
            if len(rows) > DISPLAY_LIMIT:
                result_payload["truncated"] = True
                result_payload["displayed_row_count"] = DISPLAY_LIMIT

            # Schedule background CSV export if blob storage is available
            conversation_id = self.chat_state.get("conversation_id")
            blob_store = self.chat_state.get("blob_storage")
            org_id = self.chat_state.get("org_id")
            if conversation_id and org_id and blob_store is None:
                try:
                    from app.modules.transformers.blob_storage import BlobStorage
                    blob_store = BlobStorage(
                        logger=logger,
                        config_service=self.chat_state.get("config_service"),
                        graph_provider=self.chat_state.get("graph_provider"),
                    )
                except Exception as e:
                    logger.warning("Could not initialize BlobStorage for SQL CSV export: %s", e)

            if rows and conversation_id and blob_store and org_id:
                columns = list(rows[0].keys()) if rows else []
                row_tuples = [tuple(r.get(c) for c in columns) for r in rows]
                raw_columns = columns
                raw_rows = row_tuples

                async def _save_csv_to_blob() -> Optional[dict[str, Any]]:
                    try:
                        from app.utils.conversation_tasks import _rows_to_csv_bytes
                        csv_bytes = _rows_to_csv_bytes(raw_columns, raw_rows)
                        file_name = f"query_result_{int(time.time())}.csv"
                        upload_info = await blob_store.save_conversation_file_to_storage(
                            org_id=org_id,
                            conversation_id=conversation_id,
                            file_name=file_name,
                            file_bytes=csv_bytes,
                        )
                        logger.info(
                            "SQL CSV export complete for conversation %s (%d rows)",
                            conversation_id,
                            len(raw_rows),
                        )
                        return {"type": "csv_download", **upload_info}
                    except Exception:
                        logger.exception(
                            "Background SQL CSV export failed for conversation %s",
                            conversation_id,
                        )
                        return None

                task = asyncio.create_task(_save_csv_to_blob())
                register_task(conversation_id, task)

            return self._result(True, result_payload)
        except Exception as e:
            logger.error(f"execute_query failed: {e}")
            return self._result(False, {"error": str(e)})
