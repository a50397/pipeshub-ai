# PostgreSQL Connector
## Overview
[`PostgreSQL`](https://www.postgresql.org/) is a powerful, open-source object-relational database system known for reliability, feature robustness, and performance. It supports advanced SQL, JSON, full-text search, and extensible data types.

<br></br>
<br></br>
<div align="center">
  <img src="https://raw.githubusercontent.com/pipeshub-ai/documentation/refs/heads/main/logo/postgres.png" alt="PostgreSQL Logo" width="200"/>
</div>


<br></br>
## PipesHub Actions

It has three distinct layers:
- [`PostgreSQL Client`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/sources/client/postgres/postgres.py) - creates PostgreSQL client.
<!--([`Local`](/backend/python/app/sources/client/postgres/postgres.py))-->

- [`PostgreSQL APIs`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/sources/external/postgres/postgres_.py) - provides methods to connect to PostgreSQL databases.
<!--([`Local`](/backend/python/app/sources/external/postgres/postgres_.py))-->

- [`PostgreSQL Actions`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/agents/actions/postgres/postgres.py) - actions that AI agents can do on PostgreSQL (marked with the `@tool` decorator)
<!--([`Local`](/backend/python/app/agents/actions/postgres/postgres.py))-->

<br></br>
### Supported Actions
-----
Here's what's available out of the box:
| Tool | What It Does | Parameters |
|------|--------------|------------|
| `list_tables` | List all base tables in a PostgreSQL schema | `schema_name (Optional, default: public)` |
| `get_tables_schema` | Fetch columns, primary keys, and foreign keys for a list of tables | `tables`, `schema_name (Optional, default: public)` |
| `fetch_db_schema` | Fetch the full schema including tables, columns, constraints, and views | `schema_name (Optional, default: public)`, `include_views (Optional, default: true)` |
| `execute_query` | Execute a SQL query against the configured PostgreSQL database | `query` |

**Response:** Every tool returns two things - a boolean indicating success or failure, and a JSON string with the actual data or error details.

<br></br>
### How to expose new PostgreSQL action to Agent
-----
#### 1. Go to [`PostgreSQL APIs`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/sources/external/postgres/postgres_.py)
Find the operation (method) you want to expose to the PipesHub Agent. For example, to get table statistics:
```python
async def get_table_stats(self, schemas: Optional[list[str]] = None) -> PostgresResponse:
    ...
```

#### 2. Add the tool in this [`PostgreSQL Actions`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/agents/actions/postgres/postgres.py) like below:
```python
@tool(
    app_name="postgres",
    tool_name="get_table_stats",
    description="Get row-count statistics for tables in a PostgreSQL schema",
    parameters=[
        ToolParameter(
            name="schema_name",
            type=ParameterType.STRING,
            description="PostgreSQL schema name (default: public)",
            required=False,
        ),
    ],
    returns="JSON with table statistics",
)
async def get_table_stats(self, schema_name: str = "public") -> Tuple[bool, str]:
    """Get table statistics from PostgreSQL."""
    try:
        resp = await self.client.get_table_stats(schemas=[schema_name])
        return self._result(resp.success, {"data": resp.data} if resp.success else {"error": resp.error})
    except Exception as e:
        logger.error(f"Error getting table stats: {e}")
        return False, json.dumps({"error": str(e)})
```

#### 3. How to decorate the method
- `app_name` - App Name, e.g. `postgres`
- `tool_name` - intent of the action, e.g. `get_table_stats`
- `description` - what it does in details, must be descriptive for agent to read
- `parameters` - parameters with type and purpose
