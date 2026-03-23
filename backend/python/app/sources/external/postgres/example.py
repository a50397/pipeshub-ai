# Example usage for PostgresDataSource
#
# This shows how to build a PostgresClient and use PostgresDataSource
# to introspect and query a PostgreSQL database.

import asyncio

from app.sources.client.postgres.postgres import PostgresConfig
from app.sources.external.postgres.postgres_ import PostgresDataSource


async def main() -> None:
    config = PostgresConfig(
        host="localhost",
        port=5432,
        user="user",
        password="pass",
        database="mydb",
    )
    client = await config.create_client()
    ds = PostgresDataSource(client)

    # Test connectivity
    result = await ds.test_connection()
    print(result.to_dict())

    # List schemas
    schemas = await ds.list_schemas()
    print(schemas.to_dict())

    # List tables in the public schema
    tables = await ds.list_tables(schema="public")
    print(tables.to_dict())

    # Run a custom query
    rows = await ds.execute_query("SELECT 1 AS n")
    print(rows.to_dict())

    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
