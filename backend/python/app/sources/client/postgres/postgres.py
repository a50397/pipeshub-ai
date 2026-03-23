"""Postgres client implementation (async)."""

import logging
from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError

from app.api.routes.toolsets import get_toolset_by_id
from app.config.configuration_service import ConfigurationService
from app.sources.client.iclient import IClient

logger = logging.getLogger(__name__)

try:
    import asyncpg
except ImportError:
    asyncpg = None


class PostgresClient:
    """Async Postgres client for database connections."""

    def __init__(
        self,
        host: str,
        user: str,
        password: str,
        database: Optional[str] = None,
        port: int = 5432,
        timeout: int = 30,
        ssl: Optional[Any] = None,
    ) -> None:
        if asyncpg is None:
            raise ImportError(
                "asyncpg is required for Postgres client. "
                "Install with: pip install asyncpg"
            )
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.password = password
        self.timeout = timeout
        self.ssl = ssl
        self._connection = None

    async def connect(self) -> "PostgresClient":
        if self._connection is not None:
            logger.debug("🔧 [PostgresClient] Already connected")
            return self
        try:
            logger.debug(
                f"🔧 [PostgresClient] Connecting to {self.host}:{self.port}/{self.database}"
            )
            self._connection = await asyncpg.connect(
                host=self.host,
                port=self.port,
                user=self.user,
                password=self.password,
                database=self.database,
                timeout=self.timeout,
                ssl=self.ssl,
            )
            logger.info("🔧 [PostgresClient] Successfully connected to Postgres")
            return self
        except Exception as e:
            logger.error(f"🔧 [PostgresClient] Connection failed: {e}")
            raise ConnectionError(f"Failed to connect to Postgres: {e}") from e

    async def close(self) -> None:
        if self._connection is not None:
            try:
                await self._connection.close()
                logger.info("🔧 [PostgresClient] Connection closed")
            except Exception as e:
                logger.warning(f"🔧 [PostgresClient] Failed to close connection gracefully: {e}")
            finally:
                self._connection = None

    async def is_connected(self) -> bool:
        if self._connection is None:
            return False
        try:
            await self._connection.execute("SELECT 1")
            return True
        except Exception:
            return False

    async def execute_query(
        self,
        query: str,
        params: Optional[dict[str, Any] | list[Any] | tuple] = None,
    ) -> list[dict[str, Any]]:
        if not await self.is_connected():
            await self.connect()
        try:
            stmt = await self._connection.prepare(query)
            records = await stmt.fetch(*(params or ()))
            return [dict(r) for r in records]
        except Exception as e:
            logger.error(f"🔧 [PostgresClient] Query execution failed: {e}")
            raise RuntimeError(f"Query execution failed: {e}") from e

    async def execute_query_raw(
        self,
        query: str,
        params: Optional[dict[str, Any] | list[Any] | tuple] = None,
    ) -> tuple:
        if not await self.is_connected():
            await self.connect()
        try:
            stmt = await self._connection.prepare(query)
            records = await stmt.fetch(*(params or ()))
            columns = [a.name for a in stmt.get_attributes()]
            rows = [tuple(r.values()) for r in records]
            return (columns, rows)
        except Exception as e:
            logger.error(f"🔧 [PostgresClient] Query execution failed: {e}")
            raise RuntimeError(f"Query execution failed: {e}") from e

    def get_connection_info(self) -> dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "database": self.database,
            "user": self.user,
        }

    async def __aenter__(self) -> "PostgresClient":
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
    ) -> "PostgresClient":
        instance_id = toolset_config.get("instanceId")
        if not instance_id:
            raise ValueError(
                "Postgres toolset configuration is missing required field: instanceId"
            )
        pg_instance = await get_toolset_by_id(instance_id, config_service)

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
            if not toolset_config:
                raise ValueError(
                    "Postgres toolset is not authenticated. Missing toolset configuration."
                )
            host = pick_value(pg_instance, "host", "hostname")
            port = pick_value(pg_instance, "port")
            database = pick_value(pg_instance, "database", "db", "databaseName")
            user = pick_value(toolset_config, "username", "user")
            password = pick_value(toolset_config, "password")

            if host is None:
                raise ValueError(
                    "Postgres authentication config is missing required field: host"
                )
            if user is None:
                raise ValueError(
                    "Postgres authentication config is missing required field: username"
                )

            password_value = "" if password is None else str(password)
            config = PostgresConfig(
                host=str(host),
                port=int(port) if port is not None else 5432,
                database=str(database) if database not in (None, "") else None,
                user=str(user),
                password=password_value,
                timeout=30,
                ssl=None,
            )
            logger.info("Built Postgres client from toolset config")
            return await config.create_client()
        except Exception as e:
            logger.error(f"Failed to build Postgres client from toolset config: {str(e)}")
            raise


class PostgresConfig(BaseModel):
    host: str = Field(..., description="Postgres server host")
    port: int = Field(default=5432, description="Postgres server port", ge=1, le=65535)
    database: Optional[str] = Field(
        default=None, description="Database name to connect to (optional)"
    )
    user: str = Field(..., description="Username for authentication")
    password: str = Field(default="", description="Password for authentication")
    timeout: int = Field(default=30, description="Connection timeout in seconds", gt=0)
    ssl: Optional[Any] = Field(default=None, description="SSL context or bool")

    async def create_client(self) -> PostgresClient:
        return await PostgresClient(
            host=self.host,
            port=self.port,
            database=self.database,
            user=self.user,
            password=self.password,
            timeout=self.timeout,
            ssl=self.ssl,
        ).connect()


class AuthConfig(BaseModel):
    host: str = Field(..., description="Postgres server host")
    port: int = Field(default=5432, description="Postgres server port")
    database: Optional[str] = Field(default=None, description="Database name (optional)")
    user: str = Field(..., description="Username")
    password: str = Field(default="", description="Password")
    ssl: Optional[Any] = Field(default=None, description="SSL context or bool")


class PostgresConnectorConfig(BaseModel):
    auth: AuthConfig = Field(..., description="Authentication configuration")
    timeout: int = Field(default=30, description="Connection timeout in seconds", gt=0)


class PostgresClientBuilder(IClient):
    def __init__(self, client: PostgresClient) -> None:
        self._client = client

    def get_client(self) -> PostgresClient:
        return self._client

    def get_connection_info(self) -> dict[str, Any]:
        return self._client.get_connection_info()

    @classmethod
    async def build_with_config(cls, config: PostgresConfig) -> "PostgresClientBuilder":
        return cls(client=await config.create_client())

    @classmethod
    async def build_from_services(
        cls,
        logger: logging.Logger,
        config_service: ConfigurationService,
        connector_instance_id: Optional[str] = None,
    ) -> "PostgresClientBuilder":
        try:
            logger.debug(
                f"🔧 [PostgresClientBuilder] build_from_services called with "
                f"connector_instance_id: {connector_instance_id}"
            )
            config_dict = await cls._get_connector_config(
                logger, config_service, connector_instance_id
            )
            config = PostgresConnectorConfig.model_validate(config_dict)
            logger.debug(
                f"🔧 [PostgresClientBuilder] Validated config - "
                f"host: '{config.auth.host}', port: {config.auth.port}, "
                f"database: '{config.auth.database or '(all)'}'"
            )
            client = await PostgresClient(
                host=config.auth.host,
                port=config.auth.port,
                database=config.auth.database,
                user=config.auth.user,
                password=config.auth.password,
                timeout=config.timeout,
                ssl=config.auth.ssl,
            ).connect()
            db_part = f"/{config.auth.database}" if config.auth.database else ""
            logger.info(
                f"🔧 [PostgresClientBuilder] Successfully built client for "
                f"{config.auth.user}@{config.auth.host}:{config.auth.port}{db_part}"
            )
            return cls(client=client)
        except ValidationError as e:
            logger.error(f"Invalid Postgres connector configuration: {e}")
            raise ValueError("Invalid Postgres connector configuration") from e
        except Exception as e:
            logger.error(f"Failed to build Postgres client from services: {str(e)}")
            raise

    @staticmethod
    async def _get_connector_config(
        logger: logging.Logger,
        config_service: ConfigurationService,
        connector_instance_id: Optional[str] = None,
    ) -> dict[str, Any]:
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
                    f"Failed to get Postgres connector configuration{instance_msg}"
                )
            if not isinstance(config, dict):
                instance_msg = (
                    f" for instance {connector_instance_id}"
                    if connector_instance_id
                    else ""
                )
                raise ValueError(
                    f"Invalid Postgres connector configuration format{instance_msg}"
                )
            return config
        except Exception as e:
            logger.error(f"Failed to get Postgres connector config: {e}")
            instance_msg = (
                f" for instance {connector_instance_id}"
                if connector_instance_id
                else ""
            )
            raise ValueError(
                f"Failed to get Postgres connector configuration{instance_msg}"
            ) from e


class PostgresResponse(BaseModel):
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
