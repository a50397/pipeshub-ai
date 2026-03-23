"""Generic SQL client implementation using SQLAlchemy async.

Supports MySQL (aiomysql), and any other SQLAlchemy-compatible database
with an async driver.

SQLAlchemy Documentation: https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html
"""

import logging
from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError

from app.api.routes.toolsets import get_toolset_by_id
from app.config.configuration_service import ConfigurationService
from app.sources.client.iclient import IClient

logger = logging.getLogger(__name__)

try:
    from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
    from sqlalchemy import text
except ImportError:
    create_async_engine = None  # type: ignore[assignment]
    text = None  # type: ignore[assignment]

_DIALECT_DRIVERS: dict[str, str] = {
    "mysql": "mysql+aiomysql",
    "mariadb": "mysql+aiomysql",
}

_DIALECT_DEFAULT_PORTS: dict[str, int] = {
    "mysql": 3306,
    "mariadb": 3306,
}


def _build_url(
    dialect: str,
    host: str,
    port: int,
    database: Optional[str],
    user: str,
    password: str,
) -> str:
    """Build a SQLAlchemy async connection URL from components."""
    driver = _DIALECT_DRIVERS.get(dialect.lower(), f"{dialect.lower()}+aiomysql")
    db_part = f"/{database}" if database else ""
    # URL-encode password to handle special characters
    import urllib.parse
    encoded_password = urllib.parse.quote(password, safe="")
    return f"{driver}://{user}:{encoded_password}@{host}:{port}{db_part}"


def _build_connect_args(timeout: int, ssl_ca: Optional[str] = None) -> dict:
    """Build connect_args for SQLAlchemy engine creation."""
    args: dict = {"connect_timeout": timeout}
    if ssl_ca:
        args["ssl"] = {"ca": ssl_ca}
    return args


class SQLClient:
    """Async SQL client backed by SQLAlchemy.

    Supports MySQL and other async-capable SQLAlchemy dialects.

    Args:
        url: SQLAlchemy async connection URL (e.g. mysql+aiomysql://user:pass@host/db)
        dialect: Database dialect hint for metadata queries (mysql, mariadb, ...)
        database: Default database name (optional, may be embedded in url)
        timeout: Connection timeout in seconds
    """

    def __init__(
        self,
        url: str,
        dialect: str = "mysql",
        database: Optional[str] = None,
        timeout: int = 30,
        ssl_ca: Optional[str] = None,
    ) -> None:
        if create_async_engine is None:
            raise ImportError(
                "sqlalchemy[asyncio] and aiomysql are required for SQLClient. "
                "Install with: pip install 'sqlalchemy[asyncio]' aiomysql"
            )

        logger.debug(f"🔧 [SQLClient] Initializing dialect={dialect}")

        self.dialect = dialect.lower()
        self.database = database
        self.timeout = timeout
        self.ssl_ca = ssl_ca
        self._url = url
        self._engine: Optional[AsyncEngine] = None

        logger.info(f"🔧 [SQLClient] Initialized for dialect={dialect}")

    def _get_engine(self) -> AsyncEngine:
        if self._engine is None:
            self._engine = create_async_engine(
                self._url,
                pool_pre_ping=True,
                pool_recycle=3600,
                connect_args=_build_connect_args(self.timeout, self.ssl_ca),
            )
        return self._engine

    async def connect(self) -> "SQLClient":
        """Verify connectivity by opening a test connection."""
        async with self._get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        logger.info("🔧 [SQLClient] Connection verified")
        return self

    async def close(self) -> None:
        """Dispose the connection pool."""
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            logger.info("🔧 [SQLClient] Engine disposed")

    async def is_connected(self) -> bool:
        """Check connectivity."""
        try:
            async with self._get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    async def execute_query(
        self,
        query: str,
        params: Optional[dict[str, Any] | list[Any] | tuple] = None,
    ) -> list[dict[str, Any]]:
        """Execute a SQL query and return results as list of dicts.

        Args:
            query: SQL query to execute (use :name or ? style params)
            params: Optional query parameters

        Returns:
            List of dictionaries containing query results
        """
        async with self._get_engine().connect() as conn:
            try:
                if params:
                    result = await conn.execute(text(query), params)
                else:
                    result = await conn.execute(text(query))

                if result.returns_rows:
                    keys = list(result.keys())
                    rows = result.fetchall()
                    return [dict(zip(keys, row)) for row in rows]
                else:
                    return [{"affected_rows": result.rowcount}]
            except Exception as e:
                logger.error(f"🔧 [SQLClient] Query execution failed: {e}")
                raise RuntimeError(f"Query execution failed: {e}") from e

    def get_connection_info(self) -> dict[str, Any]:
        """Get connection information (without credentials)."""
        return {
            "dialect": self.dialect,
            "database": self.database,
        }

    async def __aenter__(self) -> "SQLClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()

    @classmethod
    async def build_from_toolset(
        cls,
        toolset_config: dict[str, Any],
        logger: logging.Logger,
        config_service: ConfigurationService,
    ) -> "SQLClient":
        """Build SQLClient from toolset configuration stored in etcd.

        Args:
            toolset_config: Toolset auth configuration (username, password, etc.)
            logger: Logger instance.
            config_service: Configuration service instance.
        Returns:
            SQLClient instance.
        """
        instance_id = toolset_config.get("instanceId")
        if not instance_id:
            raise ValueError("SQL toolset configuration is missing required field: instanceId")

        sql_instance = await get_toolset_by_id(instance_id, config_service)

        def pick_value(config: dict[str, Any], *keys: str) -> Optional[Any]:
            auth_config = config.get("auth", {}) or {}
            for container in (config, auth_config):
                if not isinstance(container, dict):
                    continue
                for key in keys:
                    value = container.get(key)
                    if value not in (None, ""):
                        return value
            return None

        try:
            host = pick_value(sql_instance, "host", "hostname")
            port = pick_value(sql_instance, "port")
            database = pick_value(sql_instance, "database", "db", "databaseName")
            dialect = pick_value(sql_instance, "dialect") or "mysql"
            ssl_ca = pick_value(sql_instance, "ssl_ca", "sslCa", "ssl_ca_path")
            user = pick_value(toolset_config, "username")
            password = pick_value(toolset_config, "password")

            if host is None:
                raise ValueError(
                    "SQL authentication config is missing required field: host"
                )
            if user is None:
                raise ValueError(
                    "SQL authentication config is missing required field: username"
                )

            password_value = "" if password is None else str(password)
            default_port = _DIALECT_DEFAULT_PORTS.get(str(dialect).lower(), 3306)

            config = SQLConfig(
                host=str(host),
                port=int(port) if port is not None else default_port,
                database=str(database) if database not in (None, "") else None,
                user=str(user),
                password=password_value,
                dialect=str(dialect),
                timeout=30,
                ssl_ca=str(ssl_ca) if ssl_ca else None,
            )

            logger.info("Built SQL client from toolset config")
            return config.create_client()

        except Exception as e:
            logger.error(f"Failed to build SQL client from toolset config: {str(e)}")
            raise


class SQLConfig(BaseModel):
    """Configuration for generic SQL client."""

    host: str = Field(..., description="Database server host")
    port: int = Field(default=3306, description="Database server port", ge=1, le=65535)
    database: Optional[str] = Field(default=None, description="Database name (optional)")
    user: str = Field(..., description="Username for authentication")
    password: str = Field(default="", description="Password for authentication")
    dialect: str = Field(default="mysql", description="Database dialect (mysql, mariadb, ...)")
    timeout: int = Field(default=30, description="Connection timeout in seconds", gt=0)
    ssl_ca: Optional[str] = Field(default=None, description="Path to CA certificate for SSL/TLS")

    def create_client(self) -> SQLClient:
        """Create an SQLClient from this configuration."""
        url = _build_url(
            dialect=self.dialect,
            host=self.host,
            port=self.port,
            database=self.database,
            user=self.user,
            password=self.password,
        )
        return SQLClient(
            url=url,
            dialect=self.dialect,
            database=self.database,
            timeout=self.timeout,
            ssl_ca=self.ssl_ca,
        )


class AuthConfig(BaseModel):
    """Authentication configuration for SQL connector."""

    host: str = Field(..., description="Database server host")
    port: int = Field(default=3306, description="Database server port")
    database: Optional[str] = Field(default=None, description="Database name (optional)")
    dialect: str = Field(default="mysql", description="Database dialect")
    user: str = Field(..., description="Username")
    password: str = Field(default="", description="Password")
    ssl_ca: Optional[str] = Field(default=None, description="Path to CA certificate for SSL/TLS")


class SQLConnectorConfig(BaseModel):
    """Top-level configuration model for SQL connector."""

    auth: AuthConfig = Field(..., description="Authentication configuration")
    timeout: int = Field(default=30, description="Connection timeout in seconds", gt=0)


class SQLClientBuilder(IClient):
    """Builder class for SQL clients."""

    def __init__(self, client: SQLClient) -> None:
        self._client = client

    def get_client(self) -> SQLClient:
        """Return the SQL client object."""
        return self._client

    def get_connection_info(self) -> dict[str, Any]:
        """Return the connection information."""
        return self._client.get_connection_info()

    @classmethod
    def build_with_config(cls, config: SQLConfig) -> "SQLClientBuilder":
        """Build SQLClientBuilder with configuration."""
        return cls(client=config.create_client())

    @classmethod
    async def build_from_services(
        cls,
        logger: logging.Logger,
        config_service: ConfigurationService,
        connector_instance_id: Optional[str] = None,
    ) -> "SQLClientBuilder":
        """Build SQLClientBuilder using configuration service."""
        try:
            logger.debug(
                f"🔧 [SQLClientBuilder] build_from_services called with "
                f"connector_instance_id: {connector_instance_id}"
            )

            config_dict = await cls._get_connector_config(
                logger, config_service, connector_instance_id
            )

            config = SQLConnectorConfig.model_validate(config_dict)
            sql_config = SQLConfig(
                host=config.auth.host,
                port=config.auth.port,
                database=config.auth.database,
                user=config.auth.user,
                password=config.auth.password,
                dialect=config.auth.dialect,
                timeout=config.timeout,
                ssl_ca=config.auth.ssl_ca,
            )
            client = sql_config.create_client()

            logger.info(
                f"🔧 [SQLClientBuilder] Successfully built client for "
                f"{config.auth.user}@{config.auth.host}:{config.auth.port}"
            )
            return cls(client=client)

        except ValidationError as e:
            logger.error(f"Invalid SQL connector configuration: {e}")
            raise ValueError("Invalid SQL connector configuration") from e
        except Exception as e:
            logger.error(f"Failed to build SQL client from services: {str(e)}")
            raise

    @staticmethod
    async def _get_connector_config(
        logger: logging.Logger,
        config_service: ConfigurationService,
        connector_instance_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Fetch connector config from etcd for SQL connector."""
        try:
            config = await config_service.get_config(
                f"/services/connectors/{connector_instance_id}/config"
            )
            if not config:
                instance_msg = (
                    f" for instance {connector_instance_id}"
                    if connector_instance_id
                    else ""
                )
                raise ValueError(
                    f"Failed to get SQL connector configuration{instance_msg}"
                )
            if not isinstance(config, dict):
                raise ValueError("Invalid SQL connector configuration format")
            return config
        except Exception as e:
            logger.error(f"Failed to get SQL connector config: {e}")
            raise ValueError(
                f"Failed to get SQL connector configuration"
            ) from e


class SQLResponse(BaseModel):
    """Standard response wrapper for SQL operations."""

    success: bool = Field(..., description="Whether the request was successful")
    data: Optional[dict[str, Any] | list[Any]] = Field(
        default=None, description="Response data"
    )
    error: Optional[str] = Field(default=None, description="Error message if failed")
    message: Optional[str] = Field(default=None, description="Additional message")

    class Config:
        extra = "allow"

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)

    def to_json(self) -> str:
        return self.model_dump_json(exclude_none=True)
