# SQL Connector (MySQL / MariaDB)
## Overview
The SQL connector provides generic support for [`MySQL`](https://www.mysql.com/) and [`MariaDB`](https://mariadb.org/) databases. It uses SQLAlchemy async with aiomysql to expose schema introspection and query execution capabilities to AI agents via the standard `INFORMATION_SCHEMA` interface, making it compatible with any MySQL-compatible database.

<br></br>
<br></br>
<div align="center">
  <img src="https://raw.githubusercontent.com/pipeshub-ai/documentation/refs/heads/main/logo/sql.png" alt="SQL Logo" width="200"/>
</div>


<br></br>
## PipesHub Actions

It has three distinct layers:
- [`SQL Client`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/sources/client/sql/sql.py) - creates SQL client.
<!--([`Local`](/backend/python/app/sources/client/sql/sql.py))-->

- [`SQL APIs`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/sources/external/sql/sql_.py) - provides methods to connect to SQL databases.
<!--([`Local`](/backend/python/app/sources/external/sql/sql_.py))-->

- [`SQL Actions`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/agents/actions/sql/sql.py) - actions that AI agents can do on SQL databases (marked with the `@tool` decorator)
<!--([`Local`](/backend/python/app/agents/actions/sql/sql.py))-->

<br></br>
### Supported Actions
-----
Here's what's available out of the box:
| Tool | What It Does | Parameters |
|------|--------------|------------|
| `list_tables` | List all base tables in a database | `database_name (Optional, uses configured default)` |
| `get_tables_schema` | Fetch columns, primary keys, and foreign keys for a list of tables | `tables`, `database_name (Optional, uses configured default)` |
| `fetch_db_schema` | Fetch the full schema including tables, columns, constraints, and views | `database_name (Optional, uses configured default)`, `include_views (Optional, default: true)` |
| `execute_query` | Execute a SQL query against the configured database | `query` |

**Response:** Every tool returns two things - a boolean indicating success or failure, and a JSON string with the actual data or error details.

<br></br>
### How to expose new SQL action to Agent
-----
#### 1. Go to [`SQL APIs`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/sources/external/sql/sql_.py)
Find the operation (method) you want to expose to the PipesHub Agent. For example, to get table statistics:
```python
async def get_table_stats(self, databases: Optional[list[str]] = None) -> SQLResponse:
    ...
```

#### 2. Add the tool in this [`SQL Actions`](https://github.com/pipeshub-ai/pipeshub-ai/blob/main/backend/python/app/agents/actions/sql/sql.py) like below:
```python
@tool(
    app_name="sql",
    tool_name="get_table_stats",
    description="Get row-count estimates and last-update times for tables in a SQL database",
    parameters=[
        ToolParameter(
            name="database_name",
            type=ParameterType.STRING,
            description="Database name (uses configured default if omitted)",
            required=False,
        ),
    ],
    returns="JSON with table statistics",
)
async def get_table_stats(self, database_name: Optional[str] = None) -> Tuple[bool, str]:
    """Get table statistics from the SQL database."""
    try:
        resp = await self.client.get_table_stats(databases=[database_name] if database_name else None)
        return self._result(resp.success, {"data": resp.data} if resp.success else {"error": resp.error})
    except Exception as e:
        logger.error(f"Error getting table stats: {e}")
        return False, json.dumps({"error": str(e)})
```

#### 3. How to decorate the method
- `app_name` - App Name, e.g. `sql`
- `tool_name` - intent of the action, e.g. `get_table_stats`
- `description` - what it does in details, must be descriptive for agent to read
- `parameters` - parameters with type and purpose
